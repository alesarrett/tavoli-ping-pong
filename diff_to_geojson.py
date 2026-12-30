#!/usr/bin/env python3
"""Genera un GeoJSON del diff (aggiunti/rimossi/modificati) tra due
elements_state.json, per ispezione visiva in QGIS o simile.

Uso tipico, dopo aver lanciato generate_geojson.py e prima di committare:

    python3 diff_to_geojson.py

Confronta di default l'ultimo elements_state.json committato (git HEAD)
con quello presente nella working tree (il risultato del run appena fatto,
non ancora committato). Ogni punto in output ha una proprieta' "status"
("added" / "removed" / "modified") su cui categorizzare lo stile in QGIS,
e "osm_url" con la pagina dell'elemento su OpenStreetMap. I modificati hanno
anche "tags_changed" (chiavi) e "tags_diff" (vecchio -> nuovo), letti dallo
storico di OSM.

Per ispezionare un run NON ancora confermato:

    python3 diff_to_geojson.py --new-path elements_state.json.new
"""
import argparse
import json
import subprocess
import sys

import requests

from osm_common import HEADERS

OSM_API = "https://api.openstreetmap.org/api/0.6"


def load_state_from_git(ref, path):
    result = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True
    )
    if result.returncode != 0:
        sys.exit(f"Impossibile leggere {path} da {ref}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def load_state_from_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def diff_elements(old_state, new_state):
    old_ids = set(old_state)
    new_ids = set(new_state)
    added = sorted(new_ids - old_ids, key=int)
    removed = sorted(old_ids - new_ids, key=int)
    modified = sorted(
        (
            eid
            for eid in old_ids & new_ids
            if old_state[eid].get("version") != new_state[eid].get("version")
        ),
        key=int,
    )
    return added, removed, modified


def load_osm_urls(geojson):
    return {
        feature["properties"]["id"]: feature["properties"].get("osm_url")
        for feature in geojson["features"]
    }


def fetch_tags(osm_url, version):
    """Tag di una specifica versione dell'elemento, dallo storico OSM
    (elements_state.json non li conserva)."""
    element_type, element_id = osm_url.rstrip("/").split("/")[-2:]
    response = requests.get(
        f"{OSM_API}/{element_type}/{element_id}/{version}.json",
        headers=HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["elements"][0].get("tags", {})


def describe_tag_changes(osm_url, old_version, new_version):
    """(chiavi cambiate, descrizione leggibile); (None, motivo) se lo
    storico non e' consultabile."""
    try:
        old_tags = fetch_tags(osm_url, old_version)
        new_tags = fetch_tags(osm_url, new_version)
    except (requests.RequestException, ValueError, LookupError, AttributeError) as error:
        print(f"  tag non disponibili per {osm_url}: {error}")
        return None, "non disponibile"
    keys = sorted(
        key for key in set(old_tags) | set(new_tags) if old_tags.get(key) != new_tags.get(key)
    )
    changes = "; ".join(
        f"{key}: {old_tags.get(key, '(assente)')} -> {new_tags.get(key, '(rimosso)')}"
        for key in keys
    )
    return ", ".join(keys), changes


def build_feature(element_id, status, old_entry, new_entry, osm_url):
    entry = new_entry or old_entry
    properties = {
        "id": element_id,
        "status": status,
        "area_verde": entry.get("area_verde"),
        "osm_url": osm_url,
    }
    if status == "modified":
        moved = (old_entry.get("lon"), old_entry.get("lat")) != (
            new_entry.get("lon"),
            new_entry.get("lat"),
        )
        properties["moved"] = moved
        if moved:
            properties["old_lon"] = old_entry.get("lon")
            properties["old_lat"] = old_entry.get("lat")
        properties["tags_changed"], properties["tags_diff"] = describe_tag_changes(
            osm_url, old_entry.get("version"), new_entry.get("version")
        )
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [entry.get("lon"), entry.get("lat")]},
        "properties": properties,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--old-ref", default="HEAD", help="riferimento git dello stato precedente (default: HEAD)"
    )
    parser.add_argument("--old-path", default="elements_state.json")
    parser.add_argument(
        "--new-path",
        default="elements_state.json",
        help="file con lo stato nuovo (default: working tree, cioe' l'ultimo run)",
    )
    parser.add_argument("--geojson", default="tavoli_italia.geojson")
    parser.add_argument("-o", "--output", default="diff_tavoli.geojson")
    args = parser.parse_args()

    old_state = load_state_from_git(args.old_ref, args.old_path)
    new_state = load_state_from_file(args.new_path)

    added, removed, modified = diff_elements(old_state, new_state)

    # I link OSM (node o way) vengono dai geojson: quello committato serve
    # per i rimossi, quello nuovo (".new" se il run non e' confermato) per gli altri.
    suffix = ".new" if args.new_path.endswith(".new") else ""
    osm_urls = load_osm_urls(load_state_from_git(args.old_ref, args.geojson))
    osm_urls.update(load_osm_urls(load_state_from_file(args.geojson + suffix)))

    features = []
    for eid in added:
        features.append(build_feature(eid, "added", None, new_state[eid], osm_urls.get(eid)))
    for eid in removed:
        features.append(build_feature(eid, "removed", old_state[eid], None, osm_urls.get(eid)))
    for eid in modified:
        features.append(
            build_feature(eid, "modified", old_state[eid], new_state[eid], osm_urls.get(eid))
        )

    geojson = {"type": "FeatureCollection", "features": features}
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False, indent=2)

    print(
        f"{len(added)} aggiunti, {len(removed)} rimossi, {len(modified)} modificati "
        f"-> {args.output}"
    )


if __name__ == "__main__":
    main()
