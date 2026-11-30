"use client";
import { useMemo, useState } from "react";
import CreatableSelect from "react-select/creatable";
import { City, State } from "country-state-city";

// Major cities first, so the biggest markets are visible without typing.
const POPULAR = {
  NG: ["Lagos", "Abuja", "Port Harcourt", "Ibadan", "Kano", "Benin City", "Enugu", "Kaduna", "Abeokuta", "Owerri"],
  GH: ["Accra", "Kumasi", "Tamale", "Takoradi"],
  KE: ["Nairobi", "Mombasa", "Kisumu", "Nakuru"],
  ZA: ["Johannesburg", "Cape Town", "Durban", "Pretoria"],
  US: ["New York City", "Los Angeles", "Chicago", "Houston", "Austin", "Miami", "Atlanta", "Dallas"],
  GB: ["London", "Manchester", "Birmingham", "Leeds", "Glasgow"],
  CA: ["Toronto", "Vancouver", "Montréal", "Calgary"],
  AE: ["Dubai", "Abu Dhabi", "Sharjah"],
  IN: ["Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai"],
  AU: ["Sydney", "Melbourne", "Brisbane", "Perth"],
};

// Every city the library knows for a country, as "City, Region" when the name alone is ambiguous.
function citiesOf(country) {
  const states = Object.fromEntries(
    State.getStatesOfCountry(country).map((s) => [s.isoCode, s.name]),
  );
  const cities = City.getCitiesOfCountry(country) || [];
  const seen = new Map();
  for (const c of cities) seen.set(c.name, (seen.get(c.name) || 0) + 1);
  const options = cities.map((c) => {
    const region = states[c.stateCode] || "";
    const value = seen.get(c.name) > 1 && region ? `${c.name}, ${region}` : c.name;
    const same = !region || region.toLowerCase().startsWith(c.name.toLowerCase());
    return { value: same ? c.name : value, label: same ? c.name : `${c.name}, ${region}`, key: `${c.name}|${c.stateCode}` };
  });
  const regions = State.getStatesOfCountry(country).map((s) => ({
    value: s.name,
    label: `${s.name} (whole region)`,
    key: `region|${s.isoCode}`,
  }));
  const rank = (o) => {
    const i = (POPULAR[country] || []).indexOf(o.value.split(", ")[0]);
    return i < 0 ? 1000 : i;
  };
  const fresh = regions.filter((r) => !options.some((o) => o.value === r.value));
  return [...fresh, ...options].sort((a, b) => rank(a) - rank(b) || a.label.localeCompare(b.label));
}

const style = {
  control: (base, state) => ({
    ...base,
    minHeight: 42,
    borderRadius: 10,
    borderColor: state.isFocused ? "var(--purple, #6d5ef0)" : "var(--line, #e4e4ee)",
    boxShadow: "none",
    background: "var(--surface, #fff)",
  }),
  menu: (base) => ({ ...base, zIndex: 30 }),
};

export default function CityPicker({ country, value, onChange }) {
  const all = useMemo(() => citiesOf(country), [country]);
  const [input, setInput] = useState("");
  const shown = useMemo(() => {
    const q = input.trim().toLowerCase();
    if (!q) return all.slice(0, 150);
    const starts = all.filter((o) => o.label.toLowerCase().startsWith(q));
    const rest = all.filter((o) => !o.label.toLowerCase().startsWith(q) && o.label.toLowerCase().includes(q));
    return [...starts, ...rest].slice(0, 100);
  }, [all, input]);
  return (
    <CreatableSelect
      instanceId={`city-${country}`}
      inputId="cp-city"
      key={country}
      styles={style}
      options={shown}
      filterOption={null}
      inputValue={input}
      onInputChange={(v, meta) => meta.action !== "input-blur" && meta.action !== "menu-close" && setInput(v)}
      value={value ? { value, label: value } : null}
      onChange={(o) => onChange(o?.value || "")}
      placeholder={all.length ? "Search a city or region…" : "Type a city or area"}
      noOptionsMessage={() => "No match. Type it and press Enter to use it."}
      formatCreateLabel={(text) => `Use “${text}”`}
      isClearable
    />
  );
}
