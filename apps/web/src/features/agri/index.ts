export interface MarketplaceDescriptor {
  id: "agricultural" | "commercial";
  route: string;
  status: "foundation_ready";
}

export const AGRI_MARKETPLACE_DESCRIPTOR: MarketplaceDescriptor = {
  id: "agricultural",
  route: "/agri",
  status: "foundation_ready",
};
