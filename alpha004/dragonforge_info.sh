#!/bin/sh
printf '%s\n' 'DragonForge OS — local signed release'
cat /usr/local/share/dragonforge/release.json
cat /usr/local/share/dragonforge/release-notes.txt
printf '\nKernel: '
uname -r
printf '\nFilesystem space:\n'
df -h / /home
