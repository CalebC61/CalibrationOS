import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { resetConnectivity } from "../lib/connectivity";

jest.mock("react-router-dom", () => ({
  useNavigate: () => jest.fn(),
}), { virtual: true });

jest.mock("../components/JobEditModal", () => () => null);

jest.mock("../lib/api", () => ({
  api: { get: jest.fn(), post: jest.fn() },
  formatTime: () => "9:00 AM",
  formatDate: () => "Tue, Nov 17",
  getStoredAuth: () => ({ role: "owner", name: "Caleb" }),
  setStoredAuth: jest.fn(),
  todayStr: () => "2026-11-17",
  phoenixTodayStr: () => "2026-11-17",
  isPhoenixToday: () => true,
  isOnDayBoard: (job) => job?.status !== "cancelled" && job?.status !== "declined",
  jobStatusLabel: (status) => status || "",
}));

import Field from "./Field";
import { api } from "../lib/api";

const attentionJob = {
  id: "job-1",
  status: "complete",
  scheduled_start: "2026-11-17T16:00:00Z",
  shop_name: "Star Windshield",
  vehicle_year: 2020,
  vehicle_make: "Honda",
  vehicle_model: "Pilot",
  calibration_label: "Static",
  job_address: "1 Main St",
  price: 125,
  xero_draft_status: "needs_attention",
  xero_attention_reason: "Xero is not connected.",
  updated_at: "2026-11-17T16:00:00Z",
};

const draftedJob = {
  ...attentionJob,
  xero_draft_status: "draft",
  xero_invoice_number: "INV-9",
  xero_invoice_id: "inv-9",
  xero_attention_reason: null,
  updated_at: "2026-11-17T16:05:00Z",
};

function mockList(listed) {
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.startsWith("/jobs?")) return Promise.resolve({ data: [listed] });
    if (path.includes("/documents")) return Promise.resolve({ data: [] });
    if (path.includes("/contractor-offers")) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: [] });
  });
}

test("Retry on the field job shows the new draft when the list is still old", async () => {
  mockList(attentionJob);
  api.post.mockResolvedValue({ data: { job: draftedJob } });
  render(<Field />);

  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  fireEvent.click(await screen.findByTestId("retry-xero-draft"));

  await waitFor(() => expect(document.body.textContent).toContain("Draft INV-9 created"));
  expect(screen.queryByTestId("retry-xero-draft")).not.toBeInTheDocument();
});

test("focusing the window refreshes the field Xero outcome", async () => {
  let listed = attentionJob;
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.startsWith("/jobs?")) return Promise.resolve({ data: [listed] });
    if (path.includes("/documents")) return Promise.resolve({ data: [] });
    if (path.includes("/contractor-offers")) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: [] });
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  expect(await screen.findByText(/needs attention/)).toBeInTheDocument();

  listed = draftedJob;
  fireEvent(window, new Event("focus"));

  await waitFor(() => expect(document.body.textContent).toContain("Draft INV-9 created"));
});

test("the complete confirmation says when the card was paid", async () => {
  mockList({
    ...draftedJob,
    payment_status: "paid",
    charged_at: "2026-11-18T16:05:00Z",
    charged_amount: 185,
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  expect(await screen.findByTestId("payment-status-line")).toHaveTextContent("Paid $185.00");
  expect(screen.getByTestId("xero-draft-status")).toHaveTextContent("Draft INV-9 created");
});

test("the complete confirmation shows an invoice due date", async () => {
  mockList({
    ...draftedJob,
    payment_mode: "invoice_hold",
    payment_status: "unpaid",
    invoice_id: "in_1",
    invoice_status: "open",
    invoice_due_at: "2026-11-25",
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  expect(await screen.findByTestId("payment-status-line")).toHaveTextContent("Invoiced, due Nov 25, 2026");
});

test("the complete confirmation says when the charge failed", async () => {
  mockList({
    ...attentionJob,
    payment_status: "payment_failed",
    charge_error: "Card declined.",
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  expect(await screen.findByTestId("payment-status-line")).toHaveTextContent("Charge failed");
  expect(screen.getByTestId("xero-draft-status")).toHaveTextContent("needs attention");
});

test("the complete screen keeps Paid when a later list is still unpaid", async () => {
  const open = {
    ...attentionJob,
    status: "on_site",
    payment_mode: "charge_on_completion",
    payment_status: "unpaid",
    xero_draft_status: null,
    xero_attention_reason: null,
    price: 185,
    updated_at: "2026-11-17T16:00:00Z",
  };
  const paid = {
    ...open,
    status: "complete",
    payment_status: "paid",
    invoice_status: "paid",
    charged_at: "2026-11-17T16:05:00Z",
    charged_amount: 185,
    xero_draft_status: "draft",
    xero_invoice_number: "INV-9",
    xero_invoice_id: "inv-9",
    updated_at: "2026-11-17T16:05:00Z",
  };
  const laterUnpaid = {
    ...paid,
    payment_status: "unpaid",
    invoice_status: "open",
    charged_at: null,
    charged_amount: null,
    updated_at: "2026-11-17T16:06:00Z",
  };
  let jobsGets = 0;
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.startsWith("/jobs?")) {
      jobsGets += 1;
      return Promise.resolve({ data: [jobsGets === 1 ? open : laterUnpaid] });
    }
    if (path.includes("/documents")) {
      return Promise.resolve({ data: [{ file_name: "scan.pdf", content_type: "application/pdf", size_bytes: 1200 }] });
    }
    return Promise.resolve({ data: [] });
  });
  api.post.mockImplementation((url) => {
    if (String(url).endsWith("/complete")) return Promise.resolve({ data: { job: paid } });
    return Promise.resolve({ data: {} });
  });

  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  fireEvent.change(await screen.findByTestId("field-cal-type"), { target: { value: "static" } });
  fireEvent.click(screen.getByTestId("field-pop-none"));
  fireEvent.click(screen.getByTestId("action-complete"));

  expect(await screen.findByTestId("payment-status-line")).toHaveTextContent("Paid $185.00");
  expect(screen.getByTestId("job-complete-confirmation")).toHaveTextContent("Job complete");
});

test("a free warranty redo shows its badge and does not offer a Xero retry", async () => {
  mockList({
    ...attentionJob,
    warranty_of_job_id: "orig-1",
    warranty_eligible: true,
    warranty_label: "Warranty redo (free)",
    warranty_skip_reason: "Warranty redo (free). The redo is within 30 days of the original completion, so no Xero draft is filed and the card is not charged.",
    xero_draft_status: "skipped",
    xero_attention_reason: null,
    price: 0,
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  expect(await screen.findByTestId("warranty-badge-job-1")).toHaveTextContent("Warranty redo (free)");
  expect(screen.getByTestId("xero-draft-status")).toHaveTextContent("no Xero draft is filed");
  expect(screen.queryByTestId("retry-xero-draft")).not.toBeInTheDocument();
});

test("a desk link opens that job on the phone even when it is not on today's list", async () => {
  window.history.pushState({}, "", "/field?job=job-glass");
  const glass = {
    ...attentionJob,
    id: "job-glass",
    status: "booked",
    shop_name: "Preferred Auto Glass",
  };
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.startsWith("/jobs?")) return Promise.resolve({ data: [] });
    if (path === "/jobs/job-glass") return Promise.resolve({ data: glass });
    return Promise.resolve({ data: [] });
  });

  render(<Field />);
  expect(await screen.findByTestId("job-detail")).toHaveTextContent("Preferred Auto Glass");
  window.history.pushState({}, "", "/");
});

afterEach(() => {
  resetConnectivity();
});

function onSite(id, shop) {
  return {
    ...attentionJob,
    id,
    status: "on_site",
    shop_name: shop,
    xero_draft_status: null,
    xero_attention_reason: null,
  };
}

test("notes and PASS or FAIL reset when the tech opens another job", async () => {
  api.get.mockImplementation((url) => {
    const path = String(url);
    if (path.startsWith("/jobs?")) {
      return Promise.resolve({ data: [onSite("job-a", "Alpha Glass"), onSite("job-b", "Beta Glass")] });
    }
    return Promise.resolve({ data: [] });
  });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-a"));
  fireEvent.click(screen.getByTestId("result-fail"));
  fireEvent.change(screen.getByTestId("field-notes"), { target: { value: "windshield was wet" } });
  fireEvent.click(screen.getByTestId("field-back"));
  fireEvent.click(await screen.findByTestId("field-job-job-b"));
  expect(screen.getByTestId("field-notes")).toHaveValue("");
  expect(screen.getByTestId("result-pass").className).toContain("btn-primary");
  expect(screen.getByTestId("result-fail").className).not.toContain("btn-primary");
});

test("the $30 trip fee asks before it completes the job", async () => {
  mockList(onSite("job-1", "Star Windshield"));
  api.post.mockResolvedValue({ data: {} });
  render(<Field />);
  fireEvent.click(await screen.findByTestId("field-job-job-1"));
  fireEvent.click(screen.getByTestId("field-trip-fee"));
  expect(screen.getByTestId("field-trip-confirm")).toHaveTextContent("bills the shop $30");
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("field-trip-cancel"));
  expect(screen.queryByTestId("field-trip-confirm")).not.toBeInTheDocument();
  fireEvent.click(screen.getByTestId("field-trip-fee"));
  fireEvent.click(screen.getByTestId("field-trip-confirm-yes"));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/jobs/job-1/trip-fee", { reason: "bad_install" }));
});

test("a failed refresh keeps the jobs on screen and says it is retrying", async () => {
  mockList(attentionJob);
  render(<Field />);
  expect(await screen.findByTestId("field-job-job-1")).toBeInTheDocument();
  api.get.mockRejectedValue(Object.assign(new Error("Network Error"), { isAxiosError: true }));
  fireEvent(window, new Event("focus"));
  expect(await screen.findByTestId("offline-banner")).toHaveTextContent("Offline, retrying");
  expect(screen.getByTestId("field-job-job-1")).toBeInTheDocument();
  expect(screen.queryByText("No jobs today.")).not.toBeInTheDocument();
});

test("an expired session does not pretend the day is empty", async () => {
  api.get.mockRejectedValue({
    isAxiosError: true,
    message: "Request failed with status code 401",
    response: { status: 401 },
  });
  render(<Field />);
  await waitFor(() => expect(api.get).toHaveBeenCalled());
  expect(screen.getByText("Loading…")).toBeInTheDocument();
  expect(screen.queryByText("No jobs today.")).not.toBeInTheDocument();
  expect(screen.queryByTestId("offline-banner")).not.toBeInTheDocument();
});

test("the field list does not poll every five seconds", async () => {
  const spy = jest.spyOn(window, "setInterval");
  mockList(attentionJob);
  render(<Field />);
  expect(await screen.findByTestId("field-job-job-1")).toBeInTheDocument();
  expect(spy.mock.calls.map((call) => call[1])).not.toContain(5000);
  spy.mockRestore();
});
