#!/bin/sh

get_volume() {
  volume=$(LC_ALL=C wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null | LC_ALL=C awk '
    /\[MUTED\]/ { print "Mute"; exit }
    /^Volume:/ { printf "%.0f%%", $2 * 100 }
  ')
  if [ -z "$volume" ] && command -v pactl >/dev/null 2>&1; then
    if [ "$(LC_ALL=C pactl get-sink-mute @DEFAULT_SINK@ 2>/dev/null)" = "Mute: yes" ]; then
      volume="Mute"
    else
      volume=$(pactl get-sink-volume @DEFAULT_SINK@ 2>/dev/null | grep -Po '\d+%' | head -n 1)
    fi
  fi
}

get_battery() {
  battery=""
  for supply in /sys/class/power_supply/*; do
    [ -r "$supply/capacity" ] && [ -r "$supply/status" ] || continue
    read -r type < "$supply/type" && [ "$type" = Battery ] || continue
    if [ -r "$supply/scope" ] && read -r scope < "$supply/scope" && [ "$scope" = Device ]; then
      continue
    fi
    read -r bat_level < "$supply/capacity" || continue
    read -r bat_state < "$supply/status" || continue
    battery="$bat_level% $bat_state"
    break
  done
}

get_status() {
  get_volume
  get_battery
  mem=$(LC_ALL=C free --mega | awk '/^(Mem|Swap):/ {used += $3} END {printf "%.2f GB", used/1000}')
  cpu=$(awk '/^cpu / {printf "%.2f%%", ($2+$4)*100/($2+$4+$5); exit}' /proc/stat)
  wifi=$(nmcli -t -e no -f type,name connection show --active | sed -n 's/^802-11-wireless://p' | head -n 1)
  date=$(date +'%d.%m. %H:%M:%S')
  audio="Audio ${volume:-n/a}"
}

if [ "$1" != --notch ]; then
  get_status
  printf '%s\n' "${wifi:+$wifi | }$audio | CPU $cpu | RAM $mem | ${battery:+$battery | }$date"
  exit
fi

while :; do
  get_status
  jq -cn --args '$ARGS.positional' -- \
    "$wifi" "CPU $cpu" "RAM $mem" "$audio" "$battery" "$date" || exit 1
  sleep 0.5
done | python3 -u "$(dirname "$0")/notch.py"
