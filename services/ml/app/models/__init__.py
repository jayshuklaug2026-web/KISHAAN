"""Registry of KISHAAN's 10 planned AI/ML systems (Phase 0 cold-start safe)."""

PLANNED_AI_MODULES: dict[str, dict[str, str]] = {
    "cropsense": {"version": "0.0.0-untrained", "purpose": "Crop suitability ranking"},
    "soilsense": {"version": "0.0.0-untrained", "purpose": "Soil Health Card interpretation"},
    "landmatch": {"version": "0.0.0-untrained", "purpose": "Farmer-to-parcel matching"},
    "landprice": {"version": "0.0.0-untrained", "purpose": "Evidence-based rental estimation"},
    "agripredict": {"version": "0.0.0-untrained", "purpose": "Yield & financial simulation"},
    "commercialmatch": {"version": "0.0.0-untrained", "purpose": "Business-to-property matching"},
    "locationsense": {"version": "0.0.0-untrained", "purpose": "Logistics & catchment scoring"},
    "land_risk": {"version": "0.0.0-untrained", "purpose": "Anomaly & hazard risk flagging"},
    "multilingual_nlp": {"version": "0.0.0-untrained", "purpose": "Indic intent/entity parser"},
    "kishaan_assistant": {"version": "0.0.0-untrained", "purpose": "Grounded RAG assistant"},
}
