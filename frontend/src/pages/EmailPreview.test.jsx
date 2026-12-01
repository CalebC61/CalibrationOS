import { fireEvent, render, screen } from "@testing-library/react";

jest.mock("react-router-dom", () => {
  const React = require("react");
  return {
    Link: ({ children, to, ...rest }) => React.createElement("a", { href: typeof to === "string" ? to : "", ...rest }, children),
    NavLink: ({ children, to, ...rest }) => React.createElement("a", { href: typeof to === "string" ? to : "", ...rest }, children),
    useLocation: () => ({ pathname: "/settings", search: "" }),
    useNavigate: () => () => {},
  };
}, { virtual: true });

jest.mock("../components/Shell", () => ({ children }) => <div>{children}</div>);

jest.mock("../lib/api", () => ({
  api: { get: jest.fn() },
}));

import EmailPreview from "./EmailPreview";
import { api } from "../lib/api";

const SCRIPT = '<script>alert("owned")</script>';

test("held email renders in a sandboxed frame", async () => {
  api.get.mockImplementation((url) => {
    if (String(url).includes("/email-outbox")) {
      return Promise.resolve({
        data: [{
          id: "m1",
          to: "ada@shop.example",
          subject: "Set up <script> Glass",
          body: `<p>Hello shop</p>${SCRIPT}`,
          created_at: "2026-12-01T15:00:00Z",
        }],
      });
    }
    return Promise.resolve({ data: [] });
  });

  render(<EmailPreview bare />);
  expect(await screen.findByText("Set up <script> Glass")).toBeInTheDocument();
  fireEvent.click(screen.getByTestId("email-preview-toggle-m1"));

  const frame = screen.getByTestId("email-preview-body-m1");
  expect(frame.tagName).toBe("IFRAME");
  expect(frame).toHaveAttribute("sandbox", "");
  expect(frame.getAttribute("sandbox")).not.toMatch(/allow-scripts/);
  const srcdoc = frame.getAttribute("srcdoc") || "";
  expect(srcdoc).toContain("Hello shop");
  expect(srcdoc).toContain(SCRIPT);
  expect(srcdoc).toContain("default-src 'none'");
  expect(document.querySelector("script")).toBeNull();
});
