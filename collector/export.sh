#!/bin/sh
# 수집 DB를 CSV 3개로 뽑아 ev_data_MMDD.zip 으로 묶는다 (팀 공유·학습용)
set -e
cd "$(dirname "$0")"
mkdir -p export
sqlite3 -header -csv data/ev.sqlite "select * from charger;"      > export/charger.csv
sqlite3 -header -csv data/ev.sqlite "select * from status_event;" > export/status_event.csv
sqlite3 -header -csv data/ev.sqlite "select * from collect_log;"  > export/collect_log.csv
name="ev_data_$(date +%m%d).zip"
rm -f "$name"
zip -qr "$name" export
ls -lh "$name"
