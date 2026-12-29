#!/usr/bin/env bash

# The daemon keeps this descriptor until unlock. A lid close or sleep hook
# can reuse the lock already taken by the idle timer on this display.
if [[ -n $XDG_RUNTIME_DIR ]] && exec 9>"$XDG_RUNTIME_DIR/swaylock-${WAYLAND_DISPLAY##*/}.lock"; then
    flock -n 9
    [[ $? == 1 ]] && exit 0
fi

shopt -s nullglob nocaseglob
images=("$HOME"/.local/share/wallpapers/*.{jpg,jpeg,png,webp})

if (( ${#images[@]} )); then
    image=${images[RANDOM % ${#images[@]}]}
    swaylock -f -c 101010 -s fill -i ":$image" && exit 0
fi

# Lock even when the wallpaper directory is empty or the image cannot load.
exec swaylock -f -c 101010
