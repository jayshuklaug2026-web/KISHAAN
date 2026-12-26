import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Footer } from "@/components/Footer";
import { MarketplaceCard } from "@/components/MarketplaceCard";
import { Navbar } from "@/components/Navbar";

describe("Stage 3D-0 jsdom environment & jest-dom integration", () => {
  it("runs .test.tsx inside jsdom with document and window defined", () => {
    expect(typeof window).toBe("object");
    expect(typeof document).toBe("object");
  });

  it("renders Navbar with localized brand, tagline, and accessible navigation links", () => {
    render(<Navbar />);

    expect(screen.getByText("KISHAAN")).toBeInTheDocument();
    expect(screen.getByText("Green India, Clean India.")).toBeInTheDocument();

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(nav).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Agricultural Land" })).toHaveAttribute(
      "href",
      "/agri",
    );
    expect(
      screen.getByRole("link", { name: "Commercial & Industrial" }),
    ).toHaveAttribute("href", "/commercial");
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(screen.getByRole("link", { name: "Admin" })).toHaveAttribute(
      "href",
      "/admin",
    );
  });

  it("renders Footer within semantic contentinfo landmark", () => {
    render(<Footer />);

    const footer = screen.getByRole("contentinfo");
    expect(footer).toBeInTheDocument();
    expect(footer).toHaveTextContent("KISHAAN — Green India, Clean India.");
  });

  it("renders MarketplaceCard highlights and workspace link for agri and commercial ecosystems", () => {
    render(
      <MarketplaceCard
        title="Agricultural Land Marketplace"
        description="Verified farmland leasing."
        href="/agri"
        accent="agri"
        highlights={["State-aware unit conversions", "PostGIS discovery"]}
      />,
    );

    expect(screen.getByText("Agricultural Core")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 2, name: "Agricultural Land Marketplace" }),
    ).toBeInTheDocument();
    expect(screen.getByText("State-aware unit conversions")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Explore Workspace" })).toHaveAttribute(
      "href",
      "/agri",
    );
  });
});
