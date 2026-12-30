#!/bin/bash
# Runs every test against a stand-in model. Nothing here uses the real GPU or your chats.
cd "$(dirname "$0")" || exit 1
rm -rf /tmp/aic-data /tmp/aic-home /tmp/aic-model /tmp/aic-last.json /tmp/aic-cancel
mkdir -p /tmp/aic-home/molab; printf '#!/bin/bash\necho Ready.\n' > /tmp/aic-home/molab/gpu-on; chmod +x /tmp/aic-home/molab/gpu-on
python3 fake_model.py & A=$!
HOME=/tmp/aic-home AI_CHAT_PAUSE=0.2 AI_CHAT_DATA=/tmp/aic-data AI_CHAT_PORT=8799 AI_CHAT_GPU_PORT=8798 python3 -u ../app/server.py & B=$!
sleep 2
python3 api.py > /tmp/aic-api.out 2>&1 & C=$!; python3 memory.py > /tmp/aic-mem.out 2>&1 & D=$!; python3 recovery.py > /tmp/aic-rec.out 2>&1 & E=$!
wait $C $D $E; kill $A $B
cat /tmp/aic-api.out /tmp/aic-mem.out /tmp/aic-rec.out
! grep -q "FAIL\|Traceback" /tmp/aic-api.out /tmp/aic-mem.out /tmp/aic-rec.out
