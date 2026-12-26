#!/bin/bash
# At power-on: wait up to 40 s for the phone hotspot. If it does not come, Juno starts its own WiFi "Juno-Pi" (password juno1234).
iw dev wlan0 set power_save off 2>/dev/null
for i in $(seq 1 40); do
  act=$(nmcli -t -f NAME,DEVICE con show --active 2>/dev/null | grep ':wlan0$' | cut -d: -f1)
  if [ -n "$act" ] && [ "$act" != "Juno-AP" ]; then echo "juno-net: on $act"; exit 0; fi
  sleep 1
done
echo "juno-net: no hotspot after 40 s, starting Juno-AP"
nmcli con up Juno-AP
