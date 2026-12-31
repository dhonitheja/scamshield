"""Server-side Cognito gateway for pre-enrolled, username-based TOTP users."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from functools import lru_cache

from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import state_machine

router = APIRouter(prefix="/api/session")
COOKIE = "__Host-scamshield"
CHALLENGE = "__Host-scamshield-mfa"
CHALLENGE_SECONDS = 120
SESSION_SECONDS = 900
STREAM_SECONDS = 15


def enabled():
    return os.getenv("COGNITO_ENABLED") == "1"


def validate():
    if os.getenv("COGNITO_ENABLED", "0") not in ("0", "1"):
        raise RuntimeError("Invalid Cognito mode")
    if not enabled():
        return
    if (
        os.getenv("REQUIRE_DASHBOARD_MFA") != "1"
        or not re.fullmatch(r"[a-z]{2}-[a-z-]+-\d+_[A-Za-z0-9]+", os.getenv("COGNITO_POOL_ID", ""))
        or not re.fullmatch(r"[a-z0-9]{10,128}", os.getenv("COGNITO_CLIENT_ID", ""))
        or not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", os.getenv("DASHBOARD_ORIGIN", ""))
    ):
        raise RuntimeError("Configure Cognito pool, app client, dashboard HTTPS origin and mandatory MFA")
    try:
        Fernet(os.environ["COGNITO_SESSION_KEY"])
    except (KeyError, ValueError):
        raise RuntimeError("Configure an independent Fernet session key") from None


@lru_cache(maxsize=1)
def provider():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "cognito-idp",
        region_name=os.environ["COGNITO_POOL_ID"].split("_")[0],
        config=Config(
            connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1}, ignore_configured_endpoint_urls=True
        ),
    )


def denied():
    return HTTPException(401, "Caregiver authentication required", headers={"Cache-Control": "no-store"})


async def aws(operation, **params):
    def call():
        return getattr(provider(), operation)(**params)

    try:
        return await asyncio.to_thread(call)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        if code in {
            "NotAuthorizedException",
            "UserNotFoundException",
            "CodeMismatchException",
            "ExpiredCodeException",
            "UserNotConfirmedException",
            "PasswordResetRequiredException",
        }:
            raise denied() from None
        raise HTTPException(503, "Identity service unavailable") from None


def boundary(request):
    if not enabled():
        raise HTTPException(404)
    if (
        request.headers.get("x-scamshield-request") != "dashboard"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        or (request.method != "GET" and request.headers.get("origin") != os.environ["DASHBOARD_ORIGIN"])
        or "authorization" in request.headers
        or "x-scamshield-identity" in request.headers
    ):
        raise denied()


def storage_key(cookie, value):
    return "identity:" + cookie + ":" + hashlib.sha256(value.encode()).hexdigest()


def context():
    return [os.environ[k] for k in ("COGNITO_POOL_ID", "COGNITO_CLIENT_ID", "HOUSEHOLD_ID", "DASHBOARD_ORIGIN")]


async def store(redis, cookie, payload, seconds):
    value = secrets.token_urlsafe(32)
    key = storage_key(cookie, value)
    data = json.dumps([key, context(), payload, int(time.time()) + seconds]).encode()
    await redis.set(key, Fernet(os.environ["COGNITO_SESSION_KEY"]).encrypt(data), ex=seconds)
    response = JSONResponse(
        {"step": "mfa" if cookie == CHALLENGE else "authenticated"}, headers={"Cache-Control": "no-store"}
    )
    response.set_cookie(cookie, value, max_age=seconds, secure=True, httponly=True, samesite="strict", path="/")
    return response


async def read(redis, request, cookie, consume=False):
    value = request.cookies.get(cookie, "")
    if not re.fullmatch(r"[\w-]{43}", value):
        raise denied()
    key = storage_key(cookie, value)
    data = await (redis.getdel(key) if consume else redis.get(key))
    if not data:
        raise denied()
    saved, scope, payload, expiry = json.loads(Fernet(os.environ["COGNITO_SESSION_KEY"]).decrypt(data))
    if saved != key or scope != context() or expiry <= time.time():
        raise denied()
    return key, payload, expiry


async def member(token):
    async with asyncio.timeout(10):
        await check_membership(token)


async def check_membership(token):
    user = await aws("get_user", AccessToken=token)
    params = dict(UserPoolId=os.environ["COGNITO_POOL_ID"], Username=user["Username"])
    seen = set()
    while True:
        result = await aws("admin_list_groups_for_user", **params)
        if any(g["GroupName"] == os.environ["HOUSEHOLD_ID"] + "-caregivers" for g in result["Groups"]):
            return
        if not result.get("NextToken"):
            raise denied()
        cursor = result["NextToken"]
        if cursor in seen:
            raise HTTPException(503, "Identity service unavailable")
        seen.add(cursor)
        params["NextToken"] = cursor


async def login_limit(redis, username):
    # A separate shared bucket survives worker changes. Never store the login name.
    label = ("login:" + os.environ["COGNITO_POOL_ID"] + ":" + username.strip().casefold()).encode()
    digest = hmac.digest(os.environ["COGNITO_SESSION_KEY"].encode(), label, "sha256").hex()
    key = "identity:attempts:" + digest
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, 60, nx=True)
        count, _ = await pipe.execute()
    if count > 10:
        raise HTTPException(429, "Try again later", headers={"Retry-After": "60", "Cache-Control": "no-store"})


async def discard_cookie(redis, request, cookie):
    value = request.cookies.get(cookie, "")
    if re.fullmatch(r"[a-zA-Z0-9_-]{43}", value):
        await redis.delete(storage_key(cookie, value))


async def authorize(request):
    boundary(request)
    redis = state_machine.shared_redis
    if redis is None:
        raise HTTPException(503, "Session unavailable")
    try:
        key, token, expiry = await read(redis, request, COOKIE)
        try:
            await member(token)
        except HTTPException as exc:
            if exc.status_code == 401:
                await redis.delete(key)
            raise
        if not await redis.exists(key) or expiry <= time.time():
            raise denied()
        request.state.identity_until = min(expiry, time.time() + STREAM_SECONDS)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Session unavailable") from None


def credential_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise denied()
    return fields


async def credentials(request):
    # Do not put passwords or OTPs in validation errors.
    try:
        if (
            request.headers.get("content-type") != "application/json"
            or int(request.headers.get("content-length", "0")) > 4096
        ):
            raise denied()
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 4096:
                raise denied()
            body.extend(chunk)
        data = json.loads(body, object_pairs_hook=credential_fields)
        if not isinstance(data, dict) or not all(isinstance(v, str) and v for v in data.values()):
            raise denied()
        return data
    except Exception:
        raise denied() from None


async def logout(redis, request):
    status = 200
    try:
        if redis is None:
            raise HTTPException(503)
        _, token, _ = await read(redis, request, COOKIE, consume=True)
        await aws("global_sign_out", AccessToken=token)
    except HTTPException as exc:
        status = exc.status_code
    except Exception:
        status = 503
    try:
        await discard_cookie(redis, request, CHALLENGE)
    except Exception:
        status = 503
    body = {"step": "signed-out"} if status == 200 else {"detail": "Sign-out could not be confirmed"}
    response = JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})
    for name in (COOKIE, CHALLENGE):
        response.delete_cookie(name, secure=True, httponly=True, samesite="strict", path="/")
    return response


@router.post("/{action}")
async def session(action: str, request: Request):
    boundary(request)
    redis = state_machine.shared_redis
    if action == "logout":
        return await logout(redis, request)
    if redis is None:
        raise HTTPException(503, "Session unavailable")
    client = os.environ["COGNITO_CLIENT_ID"]
    try:
        data = await credentials(request)
        if action == "login" and set(data) == {"username", "password"}:
            username = data["username"]
            if len(username) > 128 or len(data["password"]) > 256:
                raise denied()
            await login_limit(redis, username)
            await discard_cookie(redis, request, CHALLENGE)
            # Bind the app client to the exact pool used for group authorization.
            pool = os.environ["COGNITO_POOL_ID"]
            settings = await aws("describe_user_pool_client", UserPoolId=pool, ClientId=client)
            app = settings["UserPoolClient"]
            if (
                app.get("UserPoolId") != pool
                or app.get("ClientId") != client
                or app.get("EnableTokenRevocation") is not True
                or app.get("ClientSecret")
            ):
                raise HTTPException(503, "Identity configuration unavailable")
            result = await aws(
                "initiate_auth",
                ClientId=client,
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": username, "PASSWORD": data["password"]},
            )
            if result.get("ChallengeName") != "SOFTWARE_TOKEN_MFA" or "AuthenticationResult" in result:
                raise denied()
            return await store(redis, CHALLENGE, [username, result["Session"]], CHALLENGE_SECONDS)
        if action == "mfa" and set(data) == {"code"} and re.fullmatch("[0-9]{6}", data["code"]):
            _, (username, challenge), _ = await read(redis, request, CHALLENGE, consume=True)
            result = await aws(
                "respond_to_auth_challenge",
                ClientId=client,
                ChallengeName="SOFTWARE_TOKEN_MFA",
                Session=challenge,
                ChallengeResponses={"USERNAME": username, "SOFTWARE_TOKEN_MFA_CODE": data["code"]},
            )
            auth = result.get("AuthenticationResult")
            if not auth or result.get("ChallengeName"):
                raise denied()
            token = auth["AccessToken"]
            await member(token)
            seconds = min(SESSION_SECONDS, int(auth["ExpiresIn"]) - 5)
            if seconds < 1:
                raise denied()
            await discard_cookie(redis, request, COOKIE)
            response = await store(redis, COOKIE, token, seconds)
            response.delete_cookie(CHALLENGE, secure=True, httponly=True, samesite="strict", path="/")
            return response
        raise denied()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Session unavailable") from None
