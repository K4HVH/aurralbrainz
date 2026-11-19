import json
import random
import sys

random.seed(int(sys.argv[3]))


lines = open(sys.argv[1]).read().splitlines()
random.shuffle(lines)
with open(sys.argv[2], "w") as out:
    for line in lines:
        record = json.loads(line)
        entity = record["v"]
        for release in entity.get("releases") or []:
            random.shuffle(release.get("tracks") or [])
            for key in ("label", "country"):
                random.shuffle(release.get(key) or [])
        for key in ("releases", "images", "links", "genres", "artistaliases", "aliases", "secondarytypes", "oldids", "artists", "Albums"):
            if isinstance(entity.get(key), list):
                random.shuffle(entity[key])
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
