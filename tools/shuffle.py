import json
import random
import sys

random.seed(int(sys.argv[3]))


def shuffle(value):
    if isinstance(value, dict):
        items = list(value.items())
        random.shuffle(items)
        return {k: shuffle(v) for k, v in items}
    if isinstance(value, list):
        out = [shuffle(v) for v in value]
        random.shuffle(out)
        return out
    return value


lines = open(sys.argv[1]).read().splitlines()
random.shuffle(lines)
with open(sys.argv[2], "w") as out:
    for line in lines:
        record = json.loads(line)
        entity = record["v"]
        for release in entity.get("releases") or []:
            release["tracks"] = shuffle(release.get("tracks") or [])
        for key in ("releases", "images", "links", "genres", "artistaliases", "aliases", "secondarytypes", "oldids"):
            if isinstance(entity.get(key), list):
                random.shuffle(entity[key])
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
