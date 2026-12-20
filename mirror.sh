#!/usr/bin/env bash
# Senate vote mirror: copies senate.gov's public roll-call vote files into this repo, at the
# same paths senate.gov uses, so the Capitol SITREP server (which senate.gov turns away) can
# read them from GitHub instead. Runs on GitHub Actions every 10 minutes.
#
# Polite by design: it reads the vote list for the current Congress (2 small files; 3 for the
# first 10 days of a new Congress), then
# fetches only votes it doesn't have yet, one at a time, 2 seconds apart, at most MAX per run.
# It also copies the Senate's floor schedule box (one small page: its next day in session) and
# the daily floor activity files for the last few days (4 small XML files).
set -uo pipefail
MAX=${MAX:-150}
GAP=${GAP:-2}
UA="CapitolSITREP-mirror/1.0 (+https://capitolsitrep.com/about)"
BASE=${BASE:-https://www.senate.gov/legislative/LIS}

year=$(date -u +%Y)
congress=${CONGRESS:-$(( (year - 1789) / 2 + 1 ))}
first_year=$(( 1789 + (congress - 1) * 2 ))
refused=0
sessions="$congress:1"; [ "$year" -gt "$first_year" ] && sessions="$congress:2 $congress:1"  # current session first, so new votes never wait behind backfill
# The outgoing Congress can still vote until noon on Jan 3 (it did in 2013 and 2021), but from
# Jan 1 the year says "new Congress". So for Jan 1 to 10 of a new Congress, keep reading the old
# one's last session too (engine audit, Dec. 20, 2026, finding 11).
if [ -z "${CONGRESS:-}" ] && [ "$year" = "$first_year" ] && [ "$(date -u +%m)" = 01 ] && [ "$((10#$(date -u +%d)))" -le 10 ]; then
  sessions="$sessions $((congress - 1)):2"
fi

get() { # url, out-file. Writes only a real XML answer; returns non-zero otherwise.
  [ "$refused" = 1 ] && return 1  # senate.gov already said slow down this run: ask for nothing more
  local tmp; tmp=$(mktemp)
  local code; code=$(curl -s --max-time 30 -A "$UA" -o "$tmp" -w '%{http_code}' "$1")
  sleep "$GAP"
  if [ "$code" = 200 ] && grep -q "$3" "$tmp"; then mkdir -p "$(dirname "$2")"; mv "$tmp" "$2"; return 0; fi
  rm -f "$tmp"; echo "  $code for ${1#$BASE/}"
  # 403/429 means senate.gov wants us to slow down: stop asking for the rest of this run.
  if [ "$code" = 403 ] || [ "$code" = 429 ]; then echo "senate.gov said slow down ($code); stopping until next run."; refused=1; fi
  return 1
}

fetched=0
for cs in $sessions; do
  congress=${cs%:*} s=${cs#*:}
  menu="legislative/LIS/roll_call_lists/vote_menu_${congress}_${s}.xml"
  if ! get "$BASE/roll_call_lists/vote_menu_${congress}_${s}.xml" "$menu.new" "<vote_summary"; then
    echo "No vote list yet for the ${congress}th Congress, session $s."; continue
  fi
  latest=$(grep -o '<vote_number>[0-9]*' "$menu.new" | grep -o '[0-9]*$' | sort -n | tail -1)
  latest=$((10#${latest:-0}))
  echo "Congress $congress session $s: senate.gov lists $latest vote(s)."
  dir="legislative/LIS/roll_call_votes/vote${congress}${s}"
  for n in $(seq 1 "$latest"); do
    f="$dir/vote_${congress}_${s}_$(printf %05d "$n").xml"
    [ -s "$f" ] && continue
    [ "$fetched" -ge "$MAX" ] || [ "$refused" = 1 ] && break
    get "$BASE/roll_call_votes/vote${congress}${s}/$(basename "$f")" "$f" "<roll_call_vote" && fetched=$((fetched + 1))
  done
  # Re-read the newest vote each run: senate.gov sometimes corrects a file soon after a vote.
  if [ "$latest" -gt 0 ] && [ "$refused" = 0 ]; then
    f="$dir/vote_${congress}_${s}_$(printf %05d "$latest").xml"
    get "$BASE/roll_call_votes/vote${congress}${s}/$(basename "$f")" "$f" "<roll_call_vote" || true
  fi
  mv "$menu.new" "$menu"
done
echo "Fetched $fetched new vote file(s)."

# The floor schedule box: one small page, read every run (it changes the evening before a session day).
sched="legislative/schedule/floor_schedule.htm"
if get "https://www.senate.gov/$sched" "$sched.new" 'id="proceedings_schedule"'; then
  mv "$sched.new" "$sched"
else
  rm -f "$sched.new"
fi
# The Senate's floor activity file for each of the last 4 days: every bill, amendment and
# nomination it acted on, with the result (voice votes and unanimous consent included). The file
# for a day appears the next morning and can be corrected after, so recent days are read again.
for back in 0 1 2 3; do
  d=$(date -u -d "-$back day" +%m_%d_%Y)
  fa="legislative/LIS/floor_activity/${d}_Senate_Floor.xml"
  get "https://www.senate.gov/$fa" "$fa.new" "<daily_senate_floor_activity" && mv "$fa.new" "$fa" || rm -f "$fa.new"
done
# Senate committee sites that turn away the Capitol SITREP server (the Banking Committee's, since
# Dec. 2026): their hearing lists, recent hearing pages and the PDFs on them (committees.py).
# Never stops the vote mirror: a problem there is only logged.
python3 committees.py || echo "Committee mirror had a problem; the votes above are unaffected."
date -u +%FT%TZ > last-checked.txt
