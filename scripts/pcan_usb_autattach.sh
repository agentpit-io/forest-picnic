#!/bin/bash
# PCAN-USB（CAN 小盒子）掉线后自动接回虚拟机。
# USB 重新枚举后，只要宿主能看到设备、而虚拟机还没接管，就自动 usbattach。
# 目的：避免每次掉线都要人工拔插 + 手动直通。
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
VM_NAME="l6-ubuntu"
VID="0c72"
PID="000c"
LOG="$HOME/Library/Logs/pcan-usb-attach.log"
mkdir -p "$(dirname "$LOG")"
while true; do
  if VBoxManage list runningvms 2>/dev/null | grep -q "\"$VM_NAME\""; then
    UUID=$(VBoxManage list usbhost 2>/dev/null | awk -v vid="$VID" -v pid="$PID" '
      /^UUID:/ {uuid=$2}
      /^VendorId:/ {v=tolower($2); gsub(/[()]/,"",v)}
      /^ProductId:/ {p=tolower($2); gsub(/[()]/,"",p)}
      /^Current State:/ {s=$3; if (v ~ vid && p ~ pid && s != "Captured") print uuid}
    ' | tail -1)
    if [ -n "$UUID" ]; then
      echo "$(date '+%F %T') 发现 PCAN 未接管，attach $UUID" >> "$LOG"
      VBoxManage controlvm "$VM_NAME" usbattach "$UUID" >> "$LOG" 2>&1 || true
    fi
  fi
  sleep 5
done
