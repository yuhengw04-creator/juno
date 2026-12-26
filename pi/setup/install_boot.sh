#!/bin/bash
# Run once with sudo:  sudo bash ~/juno/setup/install_boot.sh
# 1) Juno's brain starts by itself at power-on: the control page is up, the legs stay as they are (no stand-up)
# 2) WiFi: phone hotspot first; after 40 s without it, Juno makes its own WiFi "Juno-Pi" (password juno1234; the Mega wheel board has its own backup WiFi "Juno-wheels")
# Undo:  sudo systemctl disable --now juno juno-net ; sudo nmcli con delete Juno-AP
set -e
D=/home/leo/juno/setup
nmcli con show Juno-AP >/dev/null 2>&1 || nmcli con add type wifi ifname wlan0 con-name Juno-AP autoconnect no ssid Juno-Pi \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk juno1234
cp $D/juno.service $D/juno-net.service /etc/systemd/system/
chmod +x $D/juno-net.sh
systemctl daemon-reload
systemctl enable juno-net juno
systemctl restart juno
echo "done. Juno runs now and starts by itself at every power-on."
echo "Control page:  http://juno.local:8000/control   (hotspot: http://172.20.10.2:8000/control, Juno WiFi: http://10.42.0.1:8000/control)"
