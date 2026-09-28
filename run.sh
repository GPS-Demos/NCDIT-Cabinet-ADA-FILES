#!/usr/bin/env bash
set -euo pipefail

mkdir -p htmls
for item in *; do
    if [ "$item" != "htmls" ] && [ "$item" != "output" ]; then
        mv -- "$item" htmls/
    fi
done

if [ -d "htmls/output" ]; then
    mv -- htmls/output .
fi

cd htmls || exit 1

for i in *; do
    if [ -d "$i" ]; then
        if [ -f "../output/$i.json" ]; then
            cp -- "../output/$i.json" "./$i/"
        fi
        (
            cd "./$i" || exit 1
            python3 ../../../render_json.py "./$i.json"
        )
    fi
done
