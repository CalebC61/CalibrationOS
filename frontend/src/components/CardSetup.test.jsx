jest.mock("axios", () => ({
  __esModule: true,
  default: {
    create: () => ({ interceptors: { request: { use: () => {} }, response: { use: () => {} } } }),
  },
}));

jest.mock("@stripe/stripe-js", () => ({
  loadStripe: () => null,
}));

jest.mock("@stripe/react-stripe-js", () => ({
  Elements: () => null,
  PaymentElement: () => null,
  useElements: () => null,
  useStripe: () => null,
}));

import { render, screen } from "@testing-library/react";
import { CardSetup, cardSetupGate, resolveSignupPaymentMethod, SIGNUP_CARD_ELEMENT_OPTIONS, stripeErrorMessage } from "./CardSetup";

test("a live publishable key stays blocked unless the allow flag is on", () => {
  const previousKey = process.env.REACT_APP_STRIPE_PUBLISHABLE_KEY;
  const previousFlag = process.env.REACT_APP_ALLOW_LIVE_STRIPE;
  try {
    expect(cardSetupGate("pk_test_123", "")).toBe("ready");
    expect(cardSetupGate("pk_live_example", "")).toBe("live_blocked");
    expect(cardSetupGate("pk_live_example", "false")).toBe("live_blocked");
    expect(cardSetupGate("pk_live_example", "true")).toBe("ready");
    expect(cardSetupGate("", "true")).toBe("missing");

    process.env.REACT_APP_STRIPE_PUBLISHABLE_KEY = "pk_live_example";
    delete process.env.REACT_APP_ALLOW_LIVE_STRIPE;
    const { unmount } = render(<CardSetup clientSecret="seti_secret_test" onSaved={() => {}} />);
    expect(screen.getByTestId("stripe-live-blocked")).toHaveTextContent(/pk_test_/);
    unmount();

    process.env.REACT_APP_ALLOW_LIVE_STRIPE = "true";
    render(<CardSetup clientSecret="seti_secret_test" onSaved={() => {}} />);
    expect(screen.queryByTestId("stripe-live-blocked")).toBeNull();
  } finally {
    process.env.REACT_APP_STRIPE_PUBLISHABLE_KEY = previousKey;
    if (previousFlag === undefined) delete process.env.REACT_APP_ALLOW_LIVE_STRIPE;
    else process.env.REACT_APP_ALLOW_LIVE_STRIPE = previousFlag;
  }
});

test("the card form shows the card fields immediately and hides wallets", () => {
  expect(SIGNUP_CARD_ELEMENT_OPTIONS.layout).toEqual({
    type: "tabs",
    defaultCollapsed: false,
  });
  expect(SIGNUP_CARD_ELEMENT_OPTIONS.wallets).toEqual({
    applePay: "never",
    googlePay: "never",
    link: "never",
  });
});

test("maps setup_intent_unexpected_state and other Stripe errors to friendly copy", () => {
  expect(stripeErrorMessage({
    code: "setup_intent_unexpected_state",
    message: "A processing error occurred.",
  })).toBe("That card is already saved. Submit again to finish creating the shop.");
  expect(stripeErrorMessage({ code: "card_declined", message: "Your card was declined." }))
    .toMatch(/declined/i);
  expect(stripeErrorMessage({ code: "expired_card", message: "Your card has expired." }))
    .toMatch(/expired/i);
  expect(stripeErrorMessage({ message: "A processing error occurred." }))
    .toBe("Card setup failed. Check the card and try again.");
});

test("reuses a saved payment method and does not confirm again", async () => {
  const confirmSetup = jest.fn();
  const retrieveSetupIntent = jest.fn();
  const id = await resolveSignupPaymentMethod({
    savedId: "pm_saved",
    cardEdited: false,
    retrieveSetupIntent,
    confirmSetup,
  });
  expect(id).toBe("pm_saved");
  expect(confirmSetup).not.toHaveBeenCalled();
  expect(retrieveSetupIntent).not.toHaveBeenCalled();
});

test("uses a succeeded SetupIntent instead of confirming it again", async () => {
  const confirmSetup = jest.fn();
  const retrieveSetupIntent = jest.fn(async () => ({
    setupIntent: { status: "succeeded", payment_method: { id: "pm_from_intent" } },
  }));
  const id = await resolveSignupPaymentMethod({
    savedId: "",
    cardEdited: false,
    retrieveSetupIntent,
    confirmSetup,
  });
  expect(id).toBe("pm_from_intent");
  expect(confirmSetup).not.toHaveBeenCalled();
});

test("confirms once when the SetupIntent is not succeeded yet", async () => {
  const confirmSetup = jest.fn(async () => ({
    setupIntent: { status: "succeeded", payment_method: "pm_new" },
  }));
  const retrieveSetupIntent = jest.fn(async () => ({
    setupIntent: { status: "requires_payment_method" },
  }));
  const id = await resolveSignupPaymentMethod({
    savedId: "",
    cardEdited: false,
    retrieveSetupIntent,
    confirmSetup,
  });
  expect(id).toBe("pm_new");
  expect(confirmSetup).toHaveBeenCalledTimes(1);
});

test("does not reuse a succeeded card after the shop edits it", async () => {
  const confirmSetup = jest.fn(async () => ({
    error: { code: "setup_intent_unexpected_state", message: "A processing error occurred." },
  }));
  const retrieveSetupIntent = jest.fn(async () => ({
    setupIntent: { status: "succeeded", payment_method: "pm_old" },
  }));
  await expect(resolveSignupPaymentMethod({
    savedId: "",
    cardEdited: true,
    retrieveSetupIntent,
    confirmSetup,
  })).rejects.toThrow(/changed the card/i);
  expect(confirmSetup).toHaveBeenCalledTimes(1);
  expect(retrieveSetupIntent).not.toHaveBeenCalled();
});
