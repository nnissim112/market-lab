#!/bin/bash
# HistData.com free 1-minute bars (NSXUSD = Nasdaq-100, SPXUSD = S&P 500). Times are EST without daylight saving (UTC-5).
cd "$(dirname "$0")/data/histdata"
get() { # $1 pair, $2 page path (year or year/month), $3 date field, $4 datemonth field
  f="${1}_${4}.zip"; [ -s "$f" ] && return
  url="https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/$(echo $1 | tr A-Z a-z)/$2"
  curl -s -A 'Mozilla/5.0' -c cj "$url" -o page.html
  tk=$(grep -o 'name="tk" id="tk" value="[^"]*"' page.html | head -1 | sed 's/.*value="//;s/"//')
  curl -s -A 'Mozilla/5.0' -b cj -e "$url" -d "tk=$tk&date=$3&datemonth=$4&platform=ASCII&timeframe=M1&fxpair=$1" https://www.histdata.com/get.php -o "$f"
  echo "$f $(wc -c < "$f")"; sleep 3
}
for p in NSXUSD SPXUSD; do
  for y in 2023 2024 2025; do get $p $y $y $y; done
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do get $p 2026/$((10#$m)) 2026 2026$m; done
done
echo DONE
