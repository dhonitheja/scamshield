import {cleanup, render, screen, fireEvent, waitFor} from "@testing-library/react";
import {afterEach, expect, test, vi} from "vitest";
import Dashboard from "../app/page.js";

afterEach(() => {cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs();});

test("Cognito login waits for TOTP, opens the stream without a bearer and signs out", async () => {
  vi.stubEnv("NEXT_PUBLIC_COGNITO_ENABLED", "1");
  const fetcher = vi.fn(async (url, init) => {
    expect(init.headers.Authorization).toBeUndefined();
    expect(init.headers["X-ScamShield-Request"]).toBe("dashboard");
    if (url === "/api/session/login") return Response.json({step:"mfa"});
    if (url === "/api/session/mfa") return Response.json({step:"authenticated"});
    if (url === "/api/events") return new Response(new ReadableStream());
    if (url === "/api/session/logout") return Response.json({step:"signed-out"});
    return new Response("", {status:503});
  });
  vi.stubGlobal("fetch", fetcher);
  render(<Dashboard/>);
  fireEvent.change(screen.getByLabelText("Username"), {target:{value:"fixture"}});
  fireEvent.change(screen.getByLabelText("Password"), {target:{value:"example"}});
  fireEvent.click(screen.getByText("Continue"));
  fireEvent.change(await screen.findByLabelText("Authenticator code"), {target:{value:"123456"}});
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Verify code"));
  fireEvent.click(await screen.findByText("Sign out"));
  await waitFor(() => expect(screen.getByText("Signed out.")).toBeTruthy());
  expect(fetcher.mock.calls.map(c => c[0])).toContain("/api/session/logout");
  expect(screen.queryByText("Call monitor")).toBeNull();
});
