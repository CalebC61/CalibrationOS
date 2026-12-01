// Title and description for each public page. SiteChrome sets document.title from
// this on navigation, and scripts/prerender.mjs writes the same values into the
// static HTML that search engines and link previews read.

export const DEFAULT_TITLE = "The Calibration Crew";

export const PAGE_META = {
  "/": {
    title: "Mobile ADAS Calibration in Phoenix | The Calibration Crew",
    description:
      "Mobile ADAS calibration for auto glass and collision shops across the Phoenix Valley. Static, dynamic, dual, Subaru and Tesla. Call or text (480) 269-1329.",
  },
  "/services": {
    title: "ADAS Calibration Services | The Calibration Crew",
    description:
      "Static, dynamic, dual, triple / Subaru and Tesla calibrations, plus radar and camera work for collision shops. OEM procedures, at your bay or the customer's driveway.",
  },
  "/pricing": {
    title: "ADAS Calibration Pricing | The Calibration Crew",
    description:
      "Static and dynamic $125, dual $175, triple / Subaru $185, Tesla $225. A new shop's first calibration is $50. Mobile across the Phoenix Valley.",
  },
  "/service-area": {
    title: "Service Area: Phoenix Valley | The Calibration Crew",
    description:
      "Mobile ADAS calibration from Buckeye to Gold Canyon and from Black Canyon City to Casa Grande. Based in Gilbert, AZ, serving the East and West Valley.",
  },
  "/about": {
    title: "About Us | The Calibration Crew, Gilbert AZ",
    description:
      "A family-run mobile ADAS calibration company in Gilbert, AZ. Caleb has run mobile calibration routes in the Valley since 2022. Hablo Español.",
  },
  "/faq": {
    title: "FAQ | The Calibration Crew",
    description:
      "Prices, service area, hours, Tesla and radar jobs, and how a shop starts booking mobile ADAS calibration with The Calibration Crew.",
  },
  "/contact": {
    title: "Contact | The Calibration Crew",
    description:
      "Call or text (480) 269-1329 or email admin@thecalibrationcrew.us. Monday through Saturday, Gilbert, AZ and the Phoenix Valley. Hablo Español.",
  },
  "/signup": {
    title: "Create a Shop Account | The Calibration Crew",
    description: "Create a shop account in CalibrationOS to book mobile ADAS calibrations and get reports.",
  },
};
