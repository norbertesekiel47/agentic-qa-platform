# Test only, for measure_old_cart.py: the image IMAGE with a wall clock that can be shifted
# below JavaScript, by writing seconds such as +0.020 into /tmp/clock-shift. Each answer says
# how far the wall clock (new Date()) and Date.now() are ahead of the steady clock, in ms.
ARG IMAGE
FROM $IMAGE
RUN apt-get update && apt-get install -y --no-install-recommends libfaketime=0.9.10-2.1 \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s /usr/lib/*/faketime/libfaketimeMT.so.1 /usr/local/lib/libfaketime.so
COPY <<'EOF' /usr/local/lib/clock-headers.cjs
const { ServerResponse } = require("node:http")
const { writeHead } = ServerResponse.prototype
const steady = () => performance.timeOrigin + performance.now()
ServerResponse.prototype.writeHead = function (...args) {
  this.setHeader("x-wall-ahead", (new Date().getTime() - steady()).toFixed(1))
  this.setHeader("x-date-now-ahead", (Date.now() - steady()).toFixed(1))
  return writeHead.apply(this, args)
}
EOF
ENV LD_PRELOAD=/usr/local/lib/libfaketime.so FAKETIME_DONT_FAKE_MONOTONIC=1 \
    FAKETIME_TIMESTAMP_FILE=/tmp/clock-shift FAKETIME_CACHE_DURATION=1 \
    NODE_OPTIONS="--require=/usr/local/lib/clock-headers.cjs $NODE_OPTIONS"
