# Tesla standby passthrough and ordinary AP engagement

This is a paired host/Panda compatibility repair. Normal simultaneous OP/AP
engagement keeps OP lateral and longitudinal execution ownership. It does not
select the stock-AP plugin or transfer the G8 owner to STOCK at initialization.

## Evidence and scope

The reported failed start had OP and MADS disengaged, but the host transmitted
NONE steering, EAC and longitudinal frames while Panda suppressed the OEM
equivalents. OEM steering was active with AP status UNAVAILABLE, DI parking
STANDBY and DAS_status bit 26 clear. Waiting for bit 26 alone misses that start.
Ordinary simultaneous OP/AP also sends OEM steering, so steering or cruise alone
must not become a permanent parking latch. Private inputs remain outside Git.

This patch covers standby starts and confirmed manoeuvre vetoes. Starting
parking directly from already-engaged OP without a positive parking signal is
not established by those logs. Preserve the existing DI Summon rising-edge
qualification; do not claim a validated moving handover or successful parking.

## Contract

- Fully disengaged host: send no periodic 0x488/0x27D/0x2B9 occupancy frames.
  Preserve a driver cancel outside a manoeuvre guard.
- Engaged OP or MADS: preserve 50 Hz steering/NONE and 10 Hz EAC continuity even
  through latInactive gaps. Preserve active legacy long cadence, G8 OEM+1,
  fallback, candidate retry and takeover jerk limits.
- MADS-only, before primary cruise enables: Panda already reserves OEM long
  for SP. Keep neutral longitudinal readiness at the existing cadence when
  long-capable, in drive, CAN-valid, without CAN timeout, brake or stock AEB,
  and outside the manoeuvre guard. With G8 this requires the existing SP owner;
  it does not initiate a STOCK-to-SP handshake. Force both acceleration bounds
  to zero, including when actuator inputs or takeover state contain stale
  acceleration. Do not synthesize cruiseState.enabled or primary permission.
  A subsequent native driver cruise edge still uses ordinary engagement gates.
- Panda standby requires both control permissions off and host engagement
  heartbeats off (MADS heartbeat is relevant only with MADS enabled). A permission
  drop alone must not automatically hand ordinary AP execution to the OEM.
- OEM passthrough must cover both the usual forwarding hook and the independent
  0x2B9 route. Preserve relay, queue, AEB and disable-forwarding checks. Passthrough
  does not modify the configured long owner or seed a G8 ownership handshake.
- A non-NONE OEM steering rise at standby begins observation. Hold OP commands
  and the associated cruise enable while observing. Cruise alone, bit 24, elapsed
  time, or absence of bit 26 cannot resolve it.
- A new checksummed, consecutive-counter 0x39B AP status 3/4/5/6 may resolve an
  unconfirmed observation. It needs a still-on raw cruise rising edge no older
  than one second and a DI sample no older than 200 ms. Host publication then
  delivers that deferred edge through the ordinary driver/no-entry checks.
  No new enable event or engagement-floor bypass is added.
- Brake/gas or cancel invalidates the pending request; cancelling raw cruise
  also invalidates it. Late or missing confirmation grants no takeover. A normal
  TACC request without an OEM steering rise follows the existing enable path,
  including standstill and MADS-then-longitudinal engagement.
- Qualified DI Summon or bit 26 confirms yield. Confirmation cannot be cleared
  by ordinary AP status. Clear only with raw cruise off, parking inactive and at
  least 200 ms of continuous fresh OEM NONE (gaps over 60 ms restart the hold).
  DI must remain within 200 ms; if status was observed it must remain within one
  second and bit 26 must be clear. A subsequent driver edge is required.

0x39B is optional and commonly around 2 Hz; it is checked independently rather
than added as a mandatory high-rate RX dependency on all Tesla generations.
It is reserved from plugin runtime TX rules in both encoders. The rule ABI,
health layout, plugin API, steering angle/rate and acceleration limits are
unchanged. Base Tesla safety owns these addresses; a store plugin cannot repair
their forwarding by granting itself additional CAN permissions. This proposed compatibility change requires review under XPILOT.md's Tesla-source freeze.

The first paired version incorrectly required primary CC.enabled for every
periodic long frame. With MADS engaged and SP owning long, Panda blocked OEM
long while the host emitted none. The 2026-12-02 road regression exposed this
startup gap; AP11/AP12 cover neutral readiness and its vetoes. Correcting that
host condition does not change the Panda firmware or prove road engagement.

## Validation and deployment boundary

Run `tools/sp_tesla_e2e/autopark_check.py` with the project/opendbc Python paths.
It calls production CarInterface/controller and the compiled C safety dispatcher;
its failure matrix is defined before the implementation. Keep existing Tesla,
long-owner, runtime-rules and host contract checks. Safety/MISRA, board builds and
size reports are separate gates. Private log replay is recorded outside Git.

This proposal changes the base Tesla standby ownership contract and therefore
requires maintainer review of the Tesla-source freeze. Deploy a paired host and
Panda build while offroad, compare actual source/image hashes, and prepare rollback.
Software contracts, parked activation, driver-reported results and independently
reviewed road logs remain separate acceptance evidence.
