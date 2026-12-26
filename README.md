# multicharge-data

Datendateien für die App MultiCharge.

- `providers.json`: Anbieter und ihre Schreibweisen im Ladesäulenregister.
- `tariffs.json`: Ladepläne. Preisänderungen zum Stichtag sind ein zweiter Eintrag mit gleicher `id` und `validFrom`/`validUntil`.
- `stations.json`: `python3 scripts/build_stations.py <register.csv> providers.json stations.json`
- `scripts/update_prices.py`: liest wöchentlich Aral pulse, EWE Go und IONITY. **EnBW wird von Hand gepflegt.**
  Kündigt Aral Preise zu einem neuen Stichtag an, legt das Skript dafür selbst einen zweiten Eintrag an.

Bei jeder Änderung von Hand das Feld `updated` der Datei erhöhen, sonst übernimmt die App sie nicht.

Quellen: Bundesnetzagentur.de, Ladesäulenregister (CC BY 4.0, gefiltert und zusammengefasst); Ampena/ladekarten-tarife, https://github.com/jonasdannenmaier/ladekarten-tarife (CC BY 4.0, angepasst).
