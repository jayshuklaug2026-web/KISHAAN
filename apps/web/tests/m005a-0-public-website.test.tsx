import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import AboutPage from "@/app/(public)/about/page";
import ContactPage from "@/app/(public)/contact/page";
import FaqPage from "@/app/(public)/faq/page";
import HowItWorksPage from "@/app/(public)/how-it-works/page";
import HomePage from "@/app/(public)/page";
import { Footer } from "@/components/Footer";
import { Navbar } from "@/components/Navbar";
import { getMessages } from "@/lib/i18n";

describe("M005A-0 Public Website Routes, Navigation & Accessibility", () => {
  it("supports responsive accessible mobile toggle and complete public routes in Navbar", () => {
    render(<Navbar />);

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(nav).toHaveAttribute("id", "primary-nav-links");

    const toggle = screen.getByRole("button", { name: "Open navigation menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls", "primary-nav-links");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveAccessibleName("Close navigation menu");

    for (const [label, href] of [
      ["Agricultural Land", "/agri"],
      ["Commercial & Industrial", "/commercial"],
      ["How It Works", "/how-it-works"],
      ["About", "/about"],
      ["FAQ", "/faq"],
      ["Contact", "/contact"],
      ["Dashboard", "/dashboard"],
      ["Admin", "/admin"],
      ["Sign In", "/auth"],
    ] as const) {
      expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
    }

    fireEvent.click(screen.getByRole("link", { name: "About" }));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("renders Footer navigation links and honest service-status note", () => {
    render(<Footer />);

    const footer = screen.getByRole("contentinfo");
    expect(footer).toHaveTextContent("KISHAAN — Green India, Clean India.");
    const footerNav = screen.getByRole("navigation", { name: "Footer navigation" });
    expect(footerNav).toBeInTheDocument();

    expect(screen.getByRole("link", { name: "About KISHAAN" })).toHaveAttribute("href", "/about");
    expect(screen.getByRole("link", { name: "How It Works" })).toHaveAttribute(
      "href",
      "/how-it-works",
    );
    expect(screen.getByRole("link", { name: "FAQ" })).toHaveAttribute("href", "/faq");
    expect(screen.getByRole("link", { name: "Contact & Support" })).toHaveAttribute(
      "href",
      "/contact",
    );
  });

  it("renders HomePage with marketplace cards and functional public entry links", () => {
    render(<HomePage />);

    expect(
      screen.getByRole("heading", {
        level: 1,
        name: "India's AI-Powered Land Intelligence & Utilisation Marketplace",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Explore Agricultural Land" })).toHaveAttribute(
      "href",
      "/agri",
    );
    expect(screen.getByRole("link", { name: "Sign In / Register" })).toHaveAttribute(
      "href",
      "/auth",
    );
    expect(screen.getByRole("link", { name: /About KISHAAN/i })).toHaveAttribute("href", "/about");
    expect(screen.getByRole("link", { name: /Frequently Asked Questions/i })).toHaveAttribute(
      "href",
      "/faq",
    );
    expect(screen.getByRole("link", { name: /Contact & Support/i })).toHaveAttribute(
      "href",
      "/contact",
    );
  });

  it("renders AboutPage covering mission, separated verticals, and truthful trust principles", () => {
    render(<AboutPage />);

    expect(
      screen.getByRole("heading", {
        level: 1,
        name: /Building a Trustworthy, Pan-India Land Intelligence & Leasing Ecosystem/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Desh ke agriculture ko boost dena/i)).toBeInTheDocument();
    expect(screen.getByText(/For Landowners & Working Farmers/i)).toBeInTheDocument();
    expect(screen.getByText(/For Warehouses, Factories & Logistics/i)).toBeInTheDocument();
    expect(screen.getByText(/No-Fake-AI & No-Fake-Data/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See How It Works" })).toHaveAttribute(
      "href",
      "/how-it-works",
    );
  });

  it("renders HowItWorksPage separating live foundation tools from upcoming milestones", () => {
    render(<HowItWorksPage />);

    expect(
      screen.getByRole("heading", {
        level: 1,
        name: /How KISHAAN Connects Land, Farmers, and Businesses/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Available in Current Foundation/i)).toBeInTheDocument();
    expect(screen.getByText(/Scheduled & Externally Gated Capabilities/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Commercial Workspace" })).toHaveAttribute(
      "href",
      "/commercial",
    );
    expect(screen.getByRole("link", { name: "Open Agricultural Explorer" })).toHaveAttribute(
      "href",
      "/agri",
    );
  });

  it("renders FaqPage with accessible disclosure controls and accurate domain answers", () => {
    render(<FaqPage />);

    expect(
      screen.getByRole("heading", { level: 1, name: "Frequently Asked Questions" }),
    ).toBeInTheDocument();
    const summaryText =
      "Why does KISHAAN require State or District scope for units like Bigha?";
    const summary = screen.getByText(summaryText);
    const details = summary.closest("details");
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute("open");
    fireEvent.click(summary);
    expect(details).toHaveAttribute("open");
    expect(screen.getByRole("link", { name: /Go to Contact & Support/i })).toHaveAttribute(
      "href",
      "/contact",
    );
  });

  it("renders ContactPage with honest channel notice, zero fake submit forms, and working portal links", () => {
    render(<ContactPage />);

    expect(
      screen.getByRole("heading", { level: 1, name: "Contact & Support Pathways" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("Honest Channel Availability Notice");
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByRole("link", { name: "Open Sign-In Portal" })).toHaveAttribute(
      "href",
      "/auth",
    );
    expect(screen.getByRole("link", { name: "Open Documents Vault" })).toHaveAttribute(
      "href",
      "/dashboard/documents",
    );
    expect(screen.getByRole("link", { name: "Open Profile Settings" })).toHaveAttribute(
      "href",
      "/dashboard/profile",
    );
  });

  it("provides M005A-0 public navigation translations in both en and hi catalogs", () => {
    const en = getMessages("en");
    const hi = getMessages("hi");
    expect(en.nav.about).toBe("About");
    expect(en.nav.howItWorks).toBe("How It Works");
    expect(en.nav.faq).toBe("FAQ");
    expect(en.nav.contact).toBe("Contact");
    expect(hi.nav.about).toBe("परिचय");
    expect(hi.nav.howItWorks).toBe("कार्यप्रणाली");
    expect(hi.nav.faq).toBe("सामान्य प्रश्न");
    expect(hi.nav.contact).toBe("संपर्क");
  });
});
