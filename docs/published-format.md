# Published format (v1)

The build writes `dist/v1/`. The publish job mirrors that folder to R2. The app reads only these files.

The output is deterministic: the same source gives the same bytes. No file contains a build time.

## `v1/index.json`

```json
{
  "schemaVersion": 1,
  "cities": [
    {
      "region": "Pune",
      "file": "pune.json",
      "sha256": "…",
      "guides": [
        { "id": "misal", "name": { "en": "The Misal Guide" }, "placeCount": 12 }
      ]
    }
  ]
}
```

- `sha256` is the hash of the bytes of the city file. The app downloads a city file again only when the hash changes.
- Cities are sorted by `region`.

## `v1/<city>.json`

`<city>` is the folder name in `cities/`.

```json
{
  "schemaVersion": 1,
  "region": "Pune",
  "licence": "CC BY 4.0",
  "guides": [
    {
      "id": "misal",
      "name": { "en": "The Misal Guide" },
      "summary": { "en": "…" },
      "communities": [
        {
          "id": "swift-pune",
          "name": "Swift Pune",
          "url": "https://…",
          "logo": { "light": "communities/swift-pune/logo.png", "dark": "communities/swift-pune/logo-dark.png" }
        }
      ],
      "contributors": [
        { "name": "…", "url": "https://…", "community": "swift-pune" }
      ],
      "places": [
        {
          "id": "example-misal-house",
          "name": "…",
          "localName": "…",
          "area": { "en": "…" },
          "coordinate": { "latitude": 0.0, "longitude": 0.0 },
          "stations": [
            {
              "name": "…",
              "line": "…",
              "stationID": 123,
              "lineID": 4,
              "walkMinutes": 6,
              "walkMetres": 450,
              "exit": "Gate 2"
            }
          ],
          "maps": { "apple": "https://maps.apple.com/…", "google": "https://www.google.com/maps/…" },
          "mustTry": { "en": "…" },
          "note": { "en": "…" },
          "diet": ["veg"],
          "priceBand": 1,
          "payments": ["cash", "upi"],
          "lastVerified": "2026-11-26"
        }
      ]
    }
  ]
}
```

- Guides keep the order of `city.json`. Places are sorted by `id`.
- Optional source fields that are absent stay absent. `logo.dark` is absent when there is no `logo-dark.png`. `logo` is absent when there is no `logo.png`.
- Logo paths are relative to `v1/`.
- Places with `"closed": true` are left out.
- `stationID` and `lineID` are present only when the build has the private station lookup. The app must fall back to a match on `name` and `line`.
- `maps.apple` and `maps.google` are always present.
  - Apple, with id: `https://maps.apple.com/place?place-id=<id>`
  - Apple, without id: `https://maps.apple.com/?ll=<lat>,<lng>&q=<name>`
  - Google, with id: `https://www.google.com/maps/search/?api=1&query=<lat>,<lng>&query_place_id=<id>`
  - Google, without id: `https://www.google.com/maps/search/?api=1&query=<lat>,<lng>`

## `v1/communities/<id>/logo.png`, `logo-dark.png`

Copied from `communities/<id>/`, only for communities that a guide references.

## Private station lookup

The lookup is not in this repository. The publish job downloads it from a private R2 key. Its shape:

```json
{
  "regions": {
    "Pune": [
      { "stationID": 123, "name": "Deccan Gymkhana", "lineID": 4, "line": "Aqua Line", "latitude": 0.0, "longitude": 0.0 }
    ]
  }
}
```

One row for each station and line pair. The build matches `name` and `line` without regard to case or extra spaces.

With the lookup, the build also checks the walking distance against the straight-line distance from the station to the place:

- `walkMetres` must be at least 0.8 × the straight-line distance.
- `walkMetres` must be at most 4 × the straight-line distance + 300 m.

These limits are adjustable constants in `scripts/build.py`.
