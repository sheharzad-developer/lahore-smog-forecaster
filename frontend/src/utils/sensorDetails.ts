/** Provider and instrument details the API returns for each OpenAQ sensor. */
export interface SensorDetails {
  provider?: string | null;
  owner?: string | null;
  instrument?: string | null;
  is_reference_monitor?: boolean | null;
}

/**
 * One-line description of the sensor, e.g.
 *   "Low-cost sensor · AirGradient Open Air (O-1PST)"
 *   "Low-cost sensor · Hawanama AirVisual"
 * Returns null when the API sent no details, so callers can skip the label.
 */
export function sensorTypeLabel(details: SensorDetails): string | null {
  if (!details.provider) return null;

  const kind = details.is_reference_monitor ? "Reference monitor" : "Low-cost sensor";

  // Name the instrument once: "AirGradient Open Air ..." already includes the provider
  const instrument = (details.instrument ?? "").replace(" Generation 1", "");
  const product = instrument.startsWith(details.provider)
    ? instrument
    : `${details.provider} ${instrument}`.trim();

  return `${kind} · ${product}`;
}
