"use client";

import { useState } from "react";

import { CommercialMarketplacePanel } from "@/features/commercial/CommercialMarketplacePanel";
import { LandUnitConverterWidget } from "@/features/geo/LandUnitConverterWidget";
import {
  PanIndiaLocationPicker,
  type SelectedLocation,
} from "@/features/geo/PanIndiaLocationPicker";

export function CommercialExplorer() {
  const [location, setLocation] = useState<SelectedLocation>({
    state_code: "",
    district_code: "",
    subdistrict_code: "",
    village_code: "",
  });

  return (
    <div className="space-y-6">
      <PanIndiaLocationPicker onChange={setLocation} />
      <CommercialMarketplacePanel
        selectedStateCode={location.state_code}
        selectedDistrictCode={location.district_code}
      />
      <LandUnitConverterWidget
        stateCode={location.state_code}
        districtCode={location.district_code}
      />
    </div>
  );
}
