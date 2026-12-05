#!/bin/bash
set -euxo pipefail
IMAGE=ghcr.io/nhestrompia/proofci-toolchain@sha256:53211594aed3d94793010beddf3864e5bfc56b5b6038280534d4d8eedabb2515
TAG=localhost/proofci-toolchain-fast:ctr-import
sudo mkdir -p /etc/containerd /etc/docker
cat <<'EOF' | sudo tee /etc/containerd/config.toml
version = 3
[plugins.'io.containerd.transfer.v1.local']
  max_concurrent_downloads = 8
  concurrent_layer_fetch_buffer = 16777216
  max_concurrent_unpacks = 4
EOF
cat <<'EOF' | sudo tee /etc/docker/daemon.json
{"features":{"containerd-snapshotter":true}}
EOF
sudo systemctl restart containerd
sleep 2
sudo systemctl restart docker
sleep 3
docker info --format '{{json .DriverStatus}}'
rm -rf /tmp/proofci-src /tmp/oci-fast
git clone -q --depth 1 --branch t3/reduce-consumer-ci-time https://github.com/nhestrompia/proofci.git /tmp/proofci-src
mkdir /tmp/oci-fast
/usr/bin/time -f 'fast_download_seconds=%e' python3 /tmp/proofci-src/action/fast_pull.py download "$IMAGE" /tmp/oci-fast 2>/tmp/download.time
cat /tmp/download.time
cat > /tmp/write-oci.py <<'PY'
import json,sys,tarfile
from pathlib import Path
sys.path.insert(0,'/tmp/proofci-src/action')
import fast_pull
directory=Path('/tmp/oci-fast')
state=json.loads((directory/'state.json').read_text())
tag='localhost/proofci-toolchain-fast:ctr-import'
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|') as tar:
 config_name='blobs/sha256/'+state['config_digest']
 manifest_name='blobs/sha256/'+state['manifest_digest']
 fast_pull.add_bytes(tar,'oci-layout',b'{"imageLayoutVersion":"1.0.0"}')
 index={'schemaVersion':2,'mediaType':'application/vnd.oci.image.index.v1+json','manifests':[{
  'mediaType':state.get('manifest_media_type') or 'application/vnd.oci.image.manifest.v1+json',
  'digest':'sha256:'+state['manifest_digest'],'size':len(state['manifest'].encode()),
  'annotations':{'io.containerd.image.name':tag,'org.opencontainers.image.ref.name':tag.rsplit(':',1)[-1]}}]}
 fast_pull.add_bytes(tar,'index.json',json.dumps(index,separators=(',',':')).encode())
 fast_pull.add_bytes(tar,manifest_name,state['manifest'].encode())
 fast_pull.add_bytes(tar,config_name,state['config'].encode())
 for layer in state['layers']:
  fast_pull.add_file(tar,'blobs/sha256/'+layer['digest'],directory/layer['path'])
PY
start=$(python3 - <<'PY'
import time; print(time.time())
PY
)
python3 /tmp/write-oci.py | sudo ctr -n moby images import --base-name localhost/proofci-toolchain-fast - >/tmp/import.out 2>/tmp/import.err
end=$(python3 - <<'PY'
import time; print(time.time())
PY
)
python3 - "$start" "$end" <<'PY'
import sys
print('ctr_import_seconds=%.2f' % (float(sys.argv[2])-float(sys.argv[1])))
PY
cat /tmp/import.out | tail -30
cat /tmp/import.err | tail -30
sudo ctr -n moby images ls | grep proofci-toolchain-fast || true
docker image ls | grep proofci-toolchain-fast || true
/usr/bin/time -f 'container_start_seconds=%e' docker run --rm --entrypoint /bin/sh "$TAG" -c 'test -x /opt/lean/bin/lean && test -f /opt/proofci/proofci/check.py' 2>/tmp/run.time
cat /tmp/run.time
sudo journalctl -u containerd --since '10 minutes ago' --no-pager | grep -E 'layer unpacked|image unpacked|unpack' | tail -100 || true
