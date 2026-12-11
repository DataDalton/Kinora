"""
The compute pool, the user's own machines that take conversion and analysis work from the
main server. Mesh members never join it.

- link holds the encrypted connection between the relay and a worker and its handshake,
  which reuses the mesh's Ed25519 identity and TLS code
- relay runs in the pool container on the main server. Workers connect to it, and the stream
  service and the Celery workers hand it jobs over the internal networks
- worker runs on each paired machine, from the backend image with docker-compose.worker.yml
- scheduler picks the machine for a job from benchmarks and load. Workers take live
  conversions whenever they are on and background jobs only while their machine is idle
- client is what the stream service and the Celery workers call
- benchmark measures a machine on pairing and on demand
- store keeps the pool's rows in the database
"""
