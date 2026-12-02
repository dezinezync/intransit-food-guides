# InTransit Food Guides

Food places you can reach by metro, city by city, written by the Swift communities of those cities. [InTransit](https://intransit.app) shows these guides in the app.

Each city has one or more guides. Pune has "The Misal Guide".

## Add a place

1. Find your city in `cities/`, then the guide, for example `cities/pune/guides/misal/`.
2. Copy `templates/place.json` into the `places/` folder of that guide.
3. Name the file after the place, in lowercase with hyphens: `example-misal-house.json`.
4. Fill in the fields. Delete the optional fields that you do not use.
5. Add your name to `contributors` in the `guide.json` of that guide, if it is not there.
6. Open a pull request. One place for each file. Many places in one pull request are fine.

Your editor shows the description of each field and marks mistakes, because each file points to its schema through `$schema`.

### Field rules

- **Coordinate.** Use the entrance of the place, with at least 5 decimal places.
- **Stations.** Write the station name and the line name as InTransit shows them. Give two stations at most. Put the best one first.
- **Walking distance.** Take `walkMinutes` and `walkMetres` from the walking directions in Apple Maps or Google Maps, from the station exit to the place. Do not estimate them.
- **Maps identifiers.** Both are optional. If you leave them out, delete the `maps` field.
  - Apple: share the place from Apple Maps and copy the value of `place-id` from the link.
  - Google: use the place ID (`ChIJ…`) from the [Place ID Finder](https://developers.google.com/maps/documentation/places/web-service/place-id).
- **Text.** Write `mustTry` and `note` in English, under the `en` key, in your own words. Do not copy text, ratings or photos from Google, Zomato or other sites.
- **`lastVerified`.** The date on which you last confirmed that the place is open and the details are correct.

### Check your change

```bash
python3 scripts/build.py --check
```

The script needs Python 3.11 or later. To check the files against the schemas also, install `jsonschema` first:

```bash
pip install jsonschema
```

## Start a guide or a city

Open an issue first. A city must be a region that InTransit supports.

- A city is a folder in `cities/` with a `city.json`. Its `region` is the InTransit region name.
- A guide is a folder in `guides/` with a `guide.json`. Copy `templates/guide.json`. Add the guide id to `guides` in `city.json`.
- A community is a folder in `communities/` with a `community.json`, a `logo.png` (square, 512 px or larger) and, if necessary, a `logo-dark.png`. We add a logo only with the permission of the community.

## How it reaches the app

A merge to `main` runs the build. The build checks every file, adds the InTransit station identifiers and writes one JSON file for each city. The files are then copied to the InTransit CDN. The app does not read this repository.

See [docs/published-format.md](docs/published-format.md) for the output format.

## Licence

The guide data is available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Community logos are not part of that licence. They stay the property of their owners. See [LICENSE.md](LICENSE.md).
