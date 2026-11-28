ALTER TABLE research_aluminum_forecast_versions
    ADD COLUMN code TEXT NOT NULL DEFAULT '601600' CHECK (code IN ('601600', '000807'));

CREATE INDEX research_aluminum_forecast_security
    ON research_aluminum_forecast_versions (code, id DESC);
