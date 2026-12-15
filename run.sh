#!/usr/bin/env bash
set -euo pipefail
shopt -s nullglob

script_name=$(basename -- "$0")
mkdir -p htmls
for item in *; do
    if [ "$item" != "htmls" ] && [ "$item" != "output" ] && [ "$item" != "$script_name" ]; then
        mv -- "$item" htmls/
    fi
done

if [ -d "htmls/output" ] && [ ! -e "output" ]; then
    mv -- htmls/output .
fi

cd htmls

for i in */; do
    i=${i%/}
    if [ -f "../output/$i.json" ]; then
        cp -- "../output/$i.json" "./$i/"
        (
            cd "./$i"
            python3 ../../../render_json.py "./$i.json"
        ) || echo "Warning: render_json.py failed for $i" >&2
    else
        echo "Warning: skipping $i (missing ../output/$i.json)" >&2
    fi
done
