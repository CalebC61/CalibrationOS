jest.mock("react-router-dom", () => {
  const React = require("react");
  return {
    Link: ({ children, to, ...rest }) => React.createElement("a", { href: to, ...rest }, children),
    NavLink: ({ children, to, ...rest }) => React.createElement("a", { href: to, ...rest }, children),
    useLocation: () => ({ pathname: "/money", search: "" }),
    useNavigate: () => () => {},
  };
}, { virtual: true });

jest.mock("../components/Shell", () => ({ children }) => <div>{children}</div>);

jest.mock("../lib/api", () => ({
  api: { get: jest.fn(() => Promise.resolve({ data: [] })), post: jest.fn() },
  getStoredAuth: () => ({ role: "owner", name: "Caleb" }),
  setStoredAuth: () => {},
}));

import { render, screen } from "@testing-library/react";
import ChargeQueue, { chargeDue } from "./ChargeQueue";
import { api } from "../lib/api";

test("the charge queue total includes a late fee", () => {
  expect(chargeDue({ price: 100, late_fee: 25 })).toBe(125);
  expect(chargeDue({ price: 185 })).toBe(185);
  expect(chargeDue({ price: "30.10", late_fee: "0.20" })).toBe(30.3);
});

test("a job with a late fee shows the amount that will be charged", async () => {
  api.get.mockResolvedValueOnce({
    data: [{
      id: "job-1",
      shop_name: "Star Windshield",
      price: 100,
      late_fee: 25,
      vehicle_year: 2024,
      vehicle_make: "Subaru",
      vehicle_model: "Outback",
      calibration_label: "Static",
      card_brand: "visa",
      card_last4: "4242",
    }],
  });
  render(<ChargeQueue bare />);
  expect(await screen.findByText("$125.00")).toBeInTheDocument();
  expect(screen.getByText("Includes $25.00 late fee")).toBeInTheDocument();
});
