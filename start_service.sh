#!/bin/bash
# Restart the app through systemd (never start a second copy by hand:
# it would fight systemd for the port and could leave root-owned DB/log files).
set -e
sudo systemctl restart agora-webhooks
sleep 2
systemctl --no-pager --lines=0 status agora-webhooks
