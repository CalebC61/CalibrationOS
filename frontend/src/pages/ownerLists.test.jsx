import { fireEvent, render, screen } from "@testing-library/react";

jest.mock("react-router-dom", () => {
  const React = require("react");
  return {
    Link: ({ children, to, ...rest }) => React.createElement("a", { href: to, ...rest }, children),
    NavLink: ({ children, to, ...rest }) => React.createElement("a", { href: to, ...rest }, children),
    useLocation: () => ({ pathname: "/shops", search: "" }),
    useNavigate: () => () => {},
  };
}, { virtual: true });

jest.mock("../lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  getStoredAuth: () => null,
  setStoredAuth: () => {},
}));

import Invites from "./Invites";
import Requests from "./Requests";
import EmailPreview from "./EmailPreview";
import { api } from "../lib/api";

function page(items, total, pageNumber, key) {
  return { [key]: items, total, page: pageNumber, page_size: 50 };
}

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
});

test("invites and the manual-send queue page past the first fifty", async () => {
  api.get.mockImplementation((url) => {
    const path = String(url);
    const params = api.get.mock.calls.at(-1)?.[1]?.params || {};
    if (path.includes("/shops")) return Promise.resolve({ data: [] });
    if (path.includes("/invites")) {
      const pageNumber = params.page || 1;
      const id = pageNumber === 1 ? "inv-new" : "inv-old";
      return Promise.resolve({ data: page([{ id, shop_name: "Shop", recipient_email: "a@shop.example", status: "pending", expires_at: "2026-12-01T00:00:00Z" }], 80, pageNumber, "invites") });
    }
    if (path.includes("/email-log")) {
      const pageNumber = params.pending_page || 1;
      const id = pageNumber === 1 ? "mail-new" : "mail-old";
      return Promise.resolve({
        data: {
          sent: [],
          pending_manual: [{ id, to: "a@shop.example", subject: "Invite" }],
          sent_total: 0,
          pending_total: 80,
          page: 1,
          page_size: 50,
          pending_page: pageNumber,
        },
      });
    }
    return Promise.resolve({ data: [] });
  });

  render(<Invites bare />);
  expect(await screen.findByTestId("inv-inv-new")).toBeInTheDocument();
  expect(screen.getByTestId("manual-send-mail-new")).toBeInTheDocument();
  expect(screen.getByTestId("invites-pager")).toHaveTextContent("1 of 2");

  fireEvent.click(screen.getByTestId("invites-pager-next"));
  expect(await screen.findByTestId("inv-inv-old")).toBeInTheDocument();
  expect(screen.queryByTestId("inv-inv-new")).not.toBeInTheDocument();

  fireEvent.click(screen.getByTestId("manual-send-pager-next"));
  expect(await screen.findByTestId("manual-send-mail-old")).toBeInTheDocument();
});

test("shop requests show a later page, including rows that are no longer pending", async () => {
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes("/new-shops")) return Promise.resolve({ data: [] });
    if (path.includes("/shop-requests")) {
      const pageNumber = api.get.mock.calls.at(-1)?.[1]?.params?.page || 1;
      const row = pageNumber === 1
        ? { id: "req-new", shop_name: "New Glass", contact_name: "Ada", mobile: "480", email: "a@shop.example", address: "1 Main", status: "pending" }
        : { id: "req-old", shop_name: "Old Glass", contact_name: "Bo", mobile: "480", email: "b@shop.example", address: "2 Main", status: "approved" };
      return Promise.resolve({ data: page([row], 80, pageNumber, "requests") });
    }
    return Promise.resolve({ data: [] });
  });

  render(<Requests bare />);
  expect(await screen.findByTestId("approve-req-new")).toBeInTheDocument();
  fireEvent.click(screen.getByTestId("requests-pager-next"));
  expect(await screen.findByTestId("request-req-old")).toHaveTextContent("Old Glass");
  expect(screen.queryByTestId("approve-req-old")).not.toBeInTheDocument();
});

test("held email preview pages through the outbox", async () => {
  api.get.mockImplementation((url) => {
    const pageNumber = api.get.mock.calls.at(-1)?.[1]?.params?.page || 1;
    const id = pageNumber === 1 ? "mail-new" : "mail-old";
    return Promise.resolve({
      data: page([{ id, to: "a@shop.example", subject: `Held ${id}`, body: "<p>Hi</p>", created_at: "2026-12-01T15:00:00Z" }], 80, pageNumber, "emails"),
    });
  });

  render(<EmailPreview bare />);
  expect(await screen.findByTestId("email-preview-mail-new")).toHaveTextContent("Held mail-new");
  fireEvent.click(screen.getByTestId("email-preview-pager-next"));
  expect(await screen.findByTestId("email-preview-mail-old")).toHaveTextContent("Held mail-old");
});
