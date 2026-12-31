// Integration tests for caregiver actions: the real Dashboard component against a scripted backend
// (fetch is the only seam). Covers sign-in, live SSE updates, transfer/hangup/Rose flows and error handling.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import Dashboard from "../app/page.js";

const SID = "CA0001";
let push, requests, routes;

function sse() {
  let controller;
  const body = new ReadableStream({ start: c => { controller = c; } });
  let n = 0;
  push = event => controller.enqueue(new TextEncoder().encode(
    `id: 1-${++n}\nevent: call\ndata: ${JSON.stringify({ callSid: SID, turn_id: 1, current_risk: 10, peak_risk: 10,
      rose_active: false, state: "SCREENING", ...event })}\n\n`));
  return new Response(body, { status: 200 });
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_COGNITO_ENABLED", "0");
  requests = [];
  routes = {};
  vi.stubGlobal("fetch", vi.fn(async (url, init = {}) => {
    requests.push({ url, auth: init.headers?.Authorization, body: init.body && JSON.parse(init.body) });
    if (url === "/api/events") return init.headers.Authorization === "Bearer good" ? sse() : new Response("", { status: 401 });
    const handler = routes[url.split("/").pop()];
    return handler ? handler(init.body && JSON.parse(init.body)) : new Response("", { status: 404 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

async function signIn(token = "good") {
  render(<Dashboard/>);
  fireEvent.change(screen.getByLabelText("Caregiver access token"), { target: { value: token } });
  fireEvent.click(screen.getByRole("button", { name: /open dashboard/i }));
}

async function liveCall(event = {}) {
  await signIn();
  await screen.findByText("Live");
  await act(async () => push(event));
  await screen.findByText("Call overview");
}

test("shows transfer capacity, budget and degraded protection for the signed-in caregiver", async () => {
  routes.operations = () => Response.json({control:"restricted-ai", active:1, capacity:2, reserved:100, budget:100, reserve:50, coach_loss:true, ai_restricted:true});
  await signIn();
  await screen.findByText("Transfers restricted-ai");
  await screen.findByText("1 of 2 slots reserved");
  await screen.findByText("Transfer budget reached");
  await screen.findByText("AI screening unavailable");
  await screen.findByText(/Recent warning connection loss/);
  expect(requests.find(item => item.url === "/api/operations").auth).toBe("Bearer good");
});

const json = (status, data) => new Response(data ? JSON.stringify(data) : null, { status });
const button = name => screen.getByRole("button", { name });
const toast = () => screen.getAllByRole("status").at(-1).textContent;

test("safe word is sent once with the bearer token and cleared from the form", async () => {
  routes.safeword = body => { expect(body).toEqual({ digits: "246810" }); return json(204); };
  await signIn();
  await screen.findByText("Live");
  const field = screen.getByLabelText(/new safe word/i);
  fireEvent.change(field, { target: { value: "246810" } });
  fireEvent.click(button("Save safe word"));
  await waitFor(() => expect(toast()).toBe("Safe word saved."));
  expect(field.value).toBe("");
  expect(requests.find(r => r.url === "/api/safeword").auth).toBe("Bearer good");
  expect(document.body.textContent).not.toContain("246810");
});

test("rejected safe word shows the rule, not the digits", async () => {
  routes.safeword = () => json(422);
  await signIn();
  await screen.findByText("Live");
  fireEvent.change(screen.getByLabelText(/new safe word/i), { target: { value: "1234567" } });
  fireEvent.click(button("Save safe word"));
  await waitFor(() => expect(toast()).toBe("The safe word must be 6 to 12 digits."));
});

test("rejected access token signs out with a message", async () => {
  await signIn("bad");
  await screen.findByText("The caregiver access token was rejected.");
  expect(screen.getByLabelText("Caregiver access token")).toBeTruthy();
});

test("approve transfer requests a single-use credential then redeems it with the bearer token", async () => {
  routes.token = () => json(200, { token: "t1" });
  routes.transfer = () => json(204);
  await liveCall();
  fireEvent.click(button("Approve transfer"));
  await waitFor(() => expect(toast()).toBe("Transfer approved."));
  const actions = requests.filter(r => r.url.startsWith("/api/calls/"));
  expect(actions.map(r => [r.url, r.body])).toEqual([
    [`/api/calls/${SID}/token`, { action: "transfer" }],
    [`/api/calls/${SID}/transfer`, { token: "t1" }],
  ]);
  expect(actions.every(r => r.auth === "Bearer good")).toBe(true);
  await act(async () => push({ state: "APPROVED_TRANSFER" }));
  expect(button("Approve transfer").closest("fieldset").disabled).toBe(true);
});

test("failed transfer explains that screening continues and controls come back", async () => {
  routes.token = () => json(200, { token: "t1" });
  routes.transfer = () => json(502);
  await liveCall({ current_risk: 45, peak_risk: 45, state: "REVIEW" });
  fireEvent.click(button("Approve transfer"));
  await waitFor(() => expect(toast()).toMatch(/could not transfer the call\. Screening continues/));
  await act(async () => push({ current_risk: 45, peak_risk: 45, state: "REVIEW" }));
  expect(button("Approve transfer").disabled).toBe(false);
  expect(button("Approve transfer").closest("fieldset").disabled).toBe(false);
});

test("expired or stale credential reports the action is unavailable", async () => {
  routes.token = () => json(409);
  await liveCall();
  fireEvent.click(button("Approve transfer"));
  await waitFor(() => expect(toast()).toBe("This action is no longer available for this call."));
});

test("busy call state asks the caregiver to retry", async () => {
  routes.token = () => json(503);
  await liveCall();
  fireEvent.click(button("Hang up"));
  await waitFor(() => expect(toast()).toBe("The call service is busy. Try again in a moment."));
});

test("high-risk call: transfer disabled, Rose and the auto-disconnect notice shown", async () => {
  routes.rose = body => { expect(body).toEqual({ enabled: true }); return json(204); };
  await liveCall({ current_risk: 85, peak_risk: 85, state: "CONTAINMENT" });
  expect(button("Approve transfer").disabled).toBe(true);
  expect(screen.getByRole("note").textContent).toMatch(/ends automatically after about 45 seconds/);
  fireEvent.click(button("Start containment agent"));
  await waitFor(() => expect(toast()).toBe("Containment agent started."));
  await act(async () => push({ current_risk: 85, peak_risk: 85, state: "CONTAINMENT", rose_active: true }));
  expect(button("Stop containment agent")).toBeTruthy();
  expect(screen.getByRole("note").textContent).toMatch(/containment agent is on/);
});

test("hangup confirms and a 401 during an action signs out", async () => {
  routes.token = () => json(200, { token: "h1" });
  routes.hangup = () => json(204);
  await liveCall();
  fireEvent.click(button("Hang up"));
  await waitFor(() => expect(toast()).toBe("Hangup confirmed."));
  routes.token = () => json(401);
  fireEvent.click(button("Hang up"));
  await screen.findByText("Sign in again to control this call.");
  expect(screen.getByLabelText("Caregiver access token")).toBeTruthy();
});

test("bridged call offers Contain, which redeems its own single-use credential", async () => {
  routes.token = () => json(200, { token: "c1" });
  routes.contain = () => json(204);
  await liveCall({ state: "APPROVED_TRANSFER" });
  expect(button("Approve transfer").closest("fieldset").disabled).toBe(true);
  fireEvent.click(button("Contain"));
  await waitFor(() => expect(toast()).toBe("Caller moved to the containment agent."));
  expect(requests.filter(r => r.url.startsWith("/api/calls/")).map(r => [r.url, r.body])).toEqual([
    [`/api/calls/${SID}/token`, { action: "contain" }],
    [`/api/calls/${SID}/contain`, { token: "c1" }],
  ]);
});

test("unconfirmed containment warns that the senior may still be connected", async () => {
  routes.token = () => json(200, { token: "c1" });
  routes.contain = () => json(502);
  await liveCall({ state: "APPROVED_TRANSFER" });
  fireEvent.click(button("Contain"));
  await waitFor(() => expect(toast()).toMatch(/may still be connected.*Hang up/));
});

test("Contain is only offered while the call is bridged", async () => {
  await liveCall({ state: "SCREENING" });
  expect(screen.queryByRole("button", { name: "Contain" })).toBeNull();
});
