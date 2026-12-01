import { Link } from "react-router-dom";
import { FAQS, SiteChrome } from "./SiteChrome";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import Brand from "@/components/Brand";
import BlurText from "./bits/BlurText";
import { HomeMagnetic, Reveal } from "./motion/Reveal";
import "./home.css";

const PRICES = [
  ["Static", "$125", "Targets and tools, vehicle parked. Common after windshield work on camera systems."],
  ["Dynamic", "$125", "A road drive with the scan tool, when the OEM procedure calls for it."],
  ["Dual", "$175", "Static and dynamic together, when the vehicle needs both."],
  ["Triple / Subaru", "$185", "Three-camera and Subaru EyeSight calibrations, when the vehicle needs the triple procedure."],
  ["Tesla", "$225", "Tesla windshield and camera calibration, following Tesla's process."],
];

const BENEFITS = [
  ["We come to you", "Mobile service at your shop or your customer's driveway. No shuttling the car across town for the calibration."],
  ["Valley-wide, East and West", "Based in Gilbert, and covering the Phoenix Valley from Buckeye to Gold Canyon, and from Black Canyon City to Casa Grande."],
  ["Job status in your account", "Follow the job in your shop account. Same-day reports and invoices, including pre- and post-scan documentation when the job calls for it."],
  ["Same-day add-ons welcome", "Need to add a car after the route is already set? Call or text the office. If there is a slot, there is no additional charge for the same-day add-on."],
];

const QUOTES = [
  ["Caleb was above and beyond as a calibration tech.", "Customer review"],
  ["Scheduled and completed in one day! Caleb and Ruben were professional and worked quickly.", "Google review"],
  ["Caleb who found and remedied the calibration problem quickly. I highly recommend using this company.", "CBA Autoglass customer"],
  ["Caleb is a superstar for sure. We are very fortunate to have him part of our team.", "Owner of Preferred Auto Glass"],
];

function HomeLink({ to, href, children, tone = "primary" }) {
  const className = tone === "primary" ? "home-cta home-cta-primary" : "home-cta home-cta-ghost";
  const variant = tone === "primary" ? "default" : "outline";
  const inner = href
    ? <a href={href}>{children}</a>
    : <Link to={to}>{children}</Link>;
  return (
    <Button asChild variant={variant} className={className}>
      {inner}
    </Button>
  );
}

export default function HomePage() {
  return (
    <SiteChrome tone="home">
      <section className="hero">
        <div className="container hero-grid">
          <div>
            <p className="eyebrow">For auto glass shops · Phoenix Valley</p>
            <h1 className="display">
              You set the<br />glass.<br />
              <BlurText
                text="We calibrate it."
                className="hero-accent"
                animateBy="words"
                direction="bottom"
                trigger="load"
                delay={70}
                stepDuration={0.32}
                animationFrom={{ filter: "blur(4px)", opacity: 1, y: 6 }}
                animationTo={[{ filter: "blur(0px)", opacity: 1, y: 0 }]}
                easing={[0.22, 1, 0.36, 1]}
              />
            </h1>
            <p className="subhead">Mobile ADAS calibration for auto glass shops. Create a shop account in CalibrationOS to book a visit, track the job, and get the report. We come to your bay or your customer's driveway, anywhere in the Valley.</p>
            <div className="btn-row">
              <HomeMagnetic className="hero-magnet">
                <HomeLink to="/signup">Create your shop account</HomeLink>
              </HomeMagnetic>
              <HomeLink href="#how-it-works" tone="ghost">See how it works</HomeLink>
            </div>
            <p className="hero-note">Already have an account? <Link to="/portal/login">Log in to CalibrationOS</Link></p>
          </div>
          <Reveal className="job-sheet-wrap" y={16} blur>
            <Card className="job-sheet" aria-hidden="true">
              <div className="job-sheet-bar">
                <Brand size={15} />
              </div>
              <div className="job-rows">
                <article>
                  <h3>Request a calibration</h3>
                  <strong>Vehicle, calibration type, and a time that works</strong>
                  <p>Book from your shop account. Add-ons the same day are welcome.</p>
                </article>
                <article>
                  <h3>Today's job</h3>
                  <strong>Static camera calibration</strong>
                  <p>On site at your shop · report in your account</p>
                  <p className="status">Scheduled</p>
                </article>
                <article>
                  <h3>Report</h3>
                  <strong>OEM-procedure calibration report</strong>
                  <p>Same-day reports and invoices</p>
                  <p className="status">Ready</p>
                </article>
              </div>
            </Card>
          </Reveal>
        </div>
      </section>

      <section className="section" id="how-it-works">
        <div className="container">
          <p className="section-kicker">How it works</p>
          <h2 className="display">From signup to the report</h2>
          <p className="lede">CalibrationOS is how your shop gets into our books, follows the job, and keeps the paperwork in one place.</p>
          <div className="home-steps">
            <article>
              <div className="step-num">01</div>
              <h3>Create your shop account</h3>
              <p>Sign up with the shop, a card, and the service agreement. You can book in the same sitting.</p>
            </article>
            <article>
              <div className="step-num">02</div>
              <h3>Book a calibration</h3>
              <p>Tell us the vehicle, the calibration type, and a time that works. Book it from your shop account.</p>
            </article>
            <article>
              <div className="step-num">03</div>
              <h3>We come to you</h3>
              <p>We calibrate at your bay or your customer's driveway, then the report and invoice show up the same day.</p>
            </article>
          </div>
        </div>
      </section>

      <section className="section band">
        <div className="container">
          <p className="section-kicker">Services and pricing</p>
          <h2 className="display">Priced by the calibration, not by the brand</h2>
          <p className="lede">We service almost all makes and models, including Tesla. If you have a question about a specific car, call or text and we will answer right away.</p>
          <ul className="price-list">
            {PRICES.map(([name, price, copy]) => (
              <li className="price-row" key={name}>
                <div>
                  <h3>{name}</h3>
                  <p>{copy}</p>
                </div>
                <div className="price-figure">
                  <div className="amount">{price}</div>
                  <p className="each">per calibration</p>
                </div>
              </li>
            ))}
          </ul>
          <div className="btn-row">
            <HomeLink to="/pricing" tone="ghost">See full pricing and offers</HomeLink>
            <HomeLink to="/services" tone="ghost">Browse services</HomeLink>
          </div>
        </div>
      </section>

      <section className="section">
        <div className="container">
          <p className="section-kicker">First job offer</p>
          <h2 className="display">Try us for $50</h2>
          <Card className="offer-panel">
            <div className="offer-grid">
              <div className="offer-copy">
                <p className="section-kicker">Introductory rate</p>
                <div className="offer-amount">$50 <span>first calibration</span></div>
                <p>Your first job with us is $50, so you can see how the process feels in your shop before you commit to regular work.</p>
              </div>
              <Separator orientation="vertical" className="offer-rule bg-white/10" decorative />
              <Separator className="offer-rule-h bg-white/10" decorative />
              <div className="offer-copy">
                <p className="section-kicker">The 5-Star Guarantee</p>
                <h3>You only pay that $50 if the first job earns your shop a 5-star review.</h3>
                <p>If your customer does not leave your shop a 5-star review after we handle their calibration, you do not pay a dime for that first job.</p>
              </div>
            </div>
          </Card>
        </div>
      </section>

      <section className="section band">
        <div className="container">
          <p className="section-kicker">Why shops use us</p>
          <h2 className="display">Built around your bay, not a drop-off lot</h2>
          <div className="benefit-list">
            {BENEFITS.map(([title, copy]) => (
              <article key={title}>
                <h3>{title}</h3>
                <p>{copy}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="section">
        <div className="container">
          <p className="section-kicker">From shop partners and their customers</p>
          <h2 className="display">Don't take our word for it</h2>
          <p className="lede">These are reviews The Calibration Crew already uses on shop flyers.</p>
          <Reveal y={10}>
            <div className="home-quotes">
              {QUOTES.map(([quote, cite]) => (
                <blockquote className="home-quote" key={cite}>
                  <p>“{quote}”</p>
                  <cite>{cite}</cite>
                </blockquote>
              ))}
            </div>
          </Reveal>
        </div>
      </section>

      <section className="section band" id="faq">
        <div className="container">
          <p className="section-kicker">FAQ</p>
          <h2 className="display">Common questions from shops</h2>
          <Accordion type="single" collapsible defaultValue="faq-0" className="home-faq">
            {FAQS.map(([question, answer], index) => (
              <AccordionItem key={question} value={`faq-${index}`} className="home-faq-item">
                <AccordionTrigger className="home-faq-trigger">{question}</AccordionTrigger>
                <AccordionContent className="home-faq-body">{answer}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </div>
      </section>

      <section className="cta-final">
        <div className="container">
          <h2 className="display">Ready for the next windshield?</h2>
          <p className="lede">Create a shop account to get into CalibrationOS. After that, you can log in anytime to book and get reports.</p>
          <div className="btn-row">
            <HomeLink to="/signup">Create your shop account</HomeLink>
            <HomeLink to="/portal/login" tone="ghost">Log in</HomeLink>
          </div>
        </div>
      </section>
    </SiteChrome>
  );
}
