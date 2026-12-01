import { render, screen } from "@testing-library/react";

jest.mock("react-router-dom", () => {
  const React = require("react");
  return {
    Link: ({ children, to, ...rest }) => React.createElement("a", { href: to, ...rest }, children),
  };
}, { virtual: true });

jest.mock("leaflet", () => ({
  divIcon: () => ({}),
  latLngBounds: () => ({}),
}));

jest.mock("react-leaflet", () => {
  const React = require("react");
  return {
    MapContainer: ({ children }) => React.createElement("div", { "data-testid": "portal-map-canvas" }, children),
    Marker: ({ children }) => React.createElement("div", { "data-testid": "map-marker" }, children),
    Tooltip: ({ children }) => React.createElement("div", null, children),
    useMap: () => ({ setView() {}, fitBounds() {} }),
  };
});

jest.mock("../components/DarkBasemap", () => () => null);
jest.mock("../components/PortalShell", () => ({ children }) => children);

jest.mock("../lib/api", () => ({
  phoenixTodayStr: () => "2026-11-18",
  jobStatusLabel: (status) => status || "",
}));

jest.mock("../lib/portalApi", () => ({
  portalApi: { get: jest.fn() },
}));

import PortalDashboard from "./PortalDashboard";
import { portalApi } from "../lib/portalApi";

function show(day) {
  portalApi.get.mockImplementation((url) => {
    if (String(url).includes("day-map")) return Promise.resolve({ data: day });
    return Promise.resolve({ data: { setup: null } });
  });
  return render(<PortalDashboard />);
}

test("a signed shop with a card is sent to accept charge terms", async () => {
  portalApi.get.mockImplementation((url) => {
    if (String(url).includes("day-map")) return Promise.resolve({ data: { own: [], others: [], date: "2026-11-18" } });
    return Promise.resolve({
      data: {
        setup: {
          banner: true,
          allowed: false,
          has_card: true,
          accepted: false,
          charge_failed: false,
          suspended: false,
          message: "Accept the charge terms in Settings before booking.",
        },
      },
    });
  });
  render(<PortalDashboard />);
  expect(await screen.findByTestId("add-card-cta")).toHaveTextContent("Accept charge terms");
});

test("an empty route shows a note instead of a valley map", async () => {
  show({ own: [], others: [], date: "2026-11-18" });
  expect(await screen.findByTestId("portal-day-empty")).toHaveTextContent("No stops on this day");
  expect(screen.queryByTestId("portal-map")).not.toBeInTheDocument();
});

test("other stops stay on the map as a time window", async () => {
  show({
    own: [{
      id: "job-1",
      route_order: 2,
      job_lat: 33.45,
      job_lng: -112.07,
      scheduled_start: "2026-11-18T16:00:00+00:00",
      scheduled_end: "2026-11-18T17:00:00+00:00",
      status: "booked",
      vehicle_year: 2022,
      vehicle_make: "Honda",
      vehicle_model: "Civic",
      job_address: "1 E Washington St",
      calibration_label: "Static",
      customer_last_name: "Ng",
      price: 125,
    }],
    others: [{
      route_order: 1,
      job_lat: 33.111,
      job_lng: -111.222,
      arrival_start: "2026-11-18T15:00:00+00:00",
      arrival_end: "2026-11-18T16:00:00+00:00",
    }],
  });
  expect(await screen.findByTestId("portal-own-job-job-1")).toBeInTheDocument();
  expect(screen.getAllByTestId("map-marker")).toHaveLength(1);
  expect(screen.getByTestId("portal-other-stop-1")).toHaveTextContent("Stop 1");
  expect(screen.getByTestId("portal-other-stops")).toHaveTextContent("Time window only");
  expect(screen.getAllByText(/Honda/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/other shops/i)).not.toBeInTheDocument();
});

test("a free warranty redo is marked on the shop day list", async () => {
  show({
    own: [{
      id: "job-free",
      route_order: 1,
      job_lat: 33.45,
      job_lng: -112.07,
      scheduled_start: "2026-11-18T16:00:00+00:00",
      status: "booked",
      vehicle_year: 2020,
      vehicle_make: "Honda",
      vehicle_model: "Civic",
      job_address: "1 E Washington St",
      calibration_label: "Static",
      customer_last_name: "Ng",
      price: 0,
      warranty_of_job_id: "old-1",
      warranty_eligible: true,
      warranty_label: "Warranty redo (free)",
    }],
    others: [],
  });
  const banner = await screen.findByTestId("warranty-badge-job-free");
  expect(banner).toHaveTextContent("Warranty");
  expect(banner).toHaveTextContent("not charged");
});

test("today shows the last 30 days counts from the scorecard", async () => {
  portalApi.get.mockImplementation((url) => {
    if (String(url).includes("day-map")) return Promise.resolve({ data: { own: [], others: [], date: "2026-11-18" } });
    if (String(url).includes("scorecard")) {
      return Promise.resolve({
        data: {
          stats: {
            jobs_last_30_days: 12,
            completed_count: 8,
            upcoming_count: 3,
            total_spent_last_30_days: 1240,
          },
        },
      });
    }
    return Promise.resolve({ data: { setup: null } });
  });
  render(<PortalDashboard />);
  expect(await screen.findByTestId("portal-scorecard")).toBeInTheDocument();
  expect(screen.getByTestId("stat-jobs")).toHaveTextContent("12");
  expect(screen.getByTestId("stat-completed")).toHaveTextContent("8");
  expect(screen.getByTestId("stat-upcoming")).toHaveTextContent("3");
  expect(screen.getByTestId("stat-spent")).toHaveTextContent("$1240");
  expect(screen.getByText("Last 30 days")).toBeInTheDocument();
});

test("your job shows the window and an arrival inside it", async () => {
  show({
    own: [{
      id: "job-1",
      route_order: 1,
      job_lat: 33.45,
      job_lng: -112.07,
      scheduled_start: "2026-11-18T17:45:00+00:00",
      scheduled_end: "2026-11-18T18:05:00+00:00",
      estimated_arrival: "2026-11-18T17:45:00+00:00",
      arrival_window_label: "8:00–12:00",
      status: "booked",
      vehicle_year: 2022,
      vehicle_make: "Honda",
      vehicle_model: "Civic",
      job_address: "1 E Washington St",
      calibration_label: "Static",
      customer_last_name: "Ng",
      price: 125,
    }],
    others: [{
      route_order: 2,
      shop_name: "Secret Shop",
      customer_last_name: "Secret",
      job_address: "9 Secret St",
      estimated_arrival: "2026-11-18T18:30:00+00:00",
      arrival_start: "2026-11-18T17:00:00+00:00",
      arrival_end: "2026-11-18T21:00:00+00:00",
      job_lat: 33.111,
      job_lng: -111.222,
    }],
  });
  expect(await screen.findByTestId("portal-window-job-1")).toHaveTextContent("8:00–12:00");
  expect(screen.getByTestId("portal-eta-job-1")).toHaveTextContent(/Around/);
  const other = screen.getByTestId("portal-other-stop-2");
  expect(other).toHaveTextContent("Stop 2");
  expect(other).not.toHaveTextContent("Secret");
  expect(other).not.toHaveTextContent("Around");
  expect(screen.queryByText("Secret Shop")).not.toBeInTheDocument();
  expect(screen.queryByText("9 Secret St")).not.toBeInTheDocument();
});

test("a shop with no jobs of its own still sees the rest of the route", async () => {
  show({
    own: [],
    others: [{
      route_order: 1,
      job_lat: 33.111,
      job_lng: -111.222,
      arrival_start: "2026-11-18T15:00:00+00:00",
      arrival_end: "2026-11-18T16:00:00+00:00",
    }],
  });
  expect(await screen.findByTestId("portal-other-stops")).toBeInTheDocument();
  expect(screen.queryByTestId("portal-map")).not.toBeInTheDocument();
  expect(screen.queryByTestId("portal-day-empty")).not.toBeInTheDocument();
  expect(screen.getByTestId("portal-other-stop-1")).toHaveTextContent("Stop 1");
  expect(screen.getByText(/No jobs from your shop on this day/)).toBeInTheDocument();
});
