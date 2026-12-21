import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import Vault from "../app/vault/page.jsx";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test.each([401, 409, 503])("failed export (%i) clears the last verification", async status => {
  const id = "SS-2027-0042";
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(Response.json([{incident:id}]))
    .mockResolvedValueOnce(Response.json({
      result:{verified:true, chain:true, signatures:{Ed25519:true,"ML-DSA-65":true}},
      bundle:{events:[]}
    }))
    .mockResolvedValueOnce(new Response(null,{status})));
  render(<Vault/>);
  fireEvent.change(screen.getByLabelText("Vault access token"), {target:{value:"lab"}});
  fireEvent.click(screen.getByText("Open vault"));
  fireEvent.click(await screen.findByText("Synthetic · " + id));
  fireEvent.click(await screen.findByText("Export signed JSON"));
  await screen.findByText(status === 401 ? /Vault access was denied/ : /Export failed/);
  expect(screen.queryByText("Evidence verified")).toBeNull();
  expect(screen.queryByText("Export signed JSON")).toBeNull();
  if (status === 401) expect(screen.getByLabelText("Vault access token")).toBeTruthy();
});
