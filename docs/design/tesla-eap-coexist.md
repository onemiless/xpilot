# Tesla Autopark, Summon and optional EAP coexistence

This is a paired Tesla host and Panda change for tici/F413 and tizi or
mici/H725. It requires review under the Tesla-source freeze in XPILOT.md.
Plugins cannot control OEM forwarding or validate the current bus-2 frame.

## Contract

- Keep the [standby contract](tesla-autopark-standby.md) with the switch off.
  DI states 2/3/4/5/7/9 now participate in both the qualified Summon rise
  and the clear guard. State 6 is an abort. Keep the existing 200 ms fresh
  NONE hold and raw-cruise-off requirement after confirmation.
- TeslaEapCoexist defaults to false. Both UIs require offroad at the point
  of edit. Restart the driving session with matching firmware. CP_SP flags
  and safetyParam use 32 in separate namespaces. CP.flags bit 8 is an alert
  mirror only. The stock.ap plugin sets safety bit 16 after CI construction
  and retains full passthrough even if both bits are present.
- With coexistence on, explicit parking also wins after the cruise edge.
  Any nonzero validated OEM steering type, checksummed consecutive DAS_status
  AP 3/4/5/6/8, or a manoeuvre guard withdraws both permissions and both
  leases. The first OEM steering request is evaluated before forwarding.
  An active AP state is retained until a valid replacement arrives.
  An unconfirmed ambiguous steering rise still cannot authorize OP.
- An accepted OP 0x488 claims lateral ownership and reserves OEM 0x488
  and 0x27D. Only lateral ownership authorizes OP 0x27D, which cannot
  claim or renew the lease itself. An accepted OP 0x2B9 claims only
  longitudinal ownership and can reserve only OEM 0x2B9. Losing both
  permissions releases the active leases. Stock takeover clears both
  axes immediately. Each lease expires after 150 ms without a qualifying
  TX. RX and periodic updates clear expired flags across timer wrap.
  Both routing paths always forward OEM AEB and respect G8 STOCK for 0x2B9.
  The G8 request, DRAIN, counter, envelope, timeout and retry rules remain.
- Only the bus-0 to bus-2 forwarding copy of EPAS status may change.
  During OP lateral ownership and up to 150 ms from the last accepted
  enabled 0x488, healthy EAC_ACTIVE becomes EAC_AVAILABLE on 0x370
  and the matching 0x031 state. Panda updates the 0x370 byte-sum and
  0x031 SAE J1850 CRC. Stock takeover clears the release tail immediately.
  Faults, inhibited states, nonmatching states and bad checksums pass
  through unchanged. Panda safety RX, ignition and the host receive raw EPAS.
- While fully idle, the sole periodic exception is neutral SP readiness in
  Drive with healthy CAN, fresh OEM ACC off, and no brake, AEB, cancel
  or manoeuvre. The accelerator may be held. Raw cruise may be on during
  the host's debounce, including after Panda sees the DI enable edge.
  Only 0x2B9 is reserved for at most 150 ms per accepted
  neutral frame (ACC 4, both acceleration bounds 375). MADS-only readiness
  retains its own neutral path while SP owns long. Neither grants primary
  permission. On entry seed counters from OEM + 1 and angle from EPAS.
- Keep the in-car Double Pull setting. Use a real DI edge with 400 ms
  debounce, immediate only with fresh ACC off and AP not AVAILABLE.
  Keep cruise available during debounce. A moving brake press still vetoes
  a pending enable. A second pull within 600 ms during
  OP/MADS yields for 2.5 s. Only mux 1 of VCLEFT counts. Both inputs are
  optional, so without bus 1 only direct stock detection is possible.
  No synthetic lkas button on stalk-up (the MADS button toggles both ways).
- Stock takeover/handoff raises steeringDisengage and suppresses the PCM
  edge independently of the mixed-control event filter. Residual cruise
  cannot re-engage OP. Only a witnessed steering override of confirmed AP
  can request a neutral silent TACC cancel after exit, from 120 to 1000 ms
  at most 25 Hz, outside every manoeuvre and AEB veto. A fresh driver
  request is required after cruise off. There is no forced EAP enable.

## Failure matrix and evidence boundary

| Failure | Offline gate |
| --- | --- |
| Unwanted legacy standby TX, missed AP confirmation, MADS startup gap | autopark_check AP1-12 |
| Missing parking phases, early or lost driver edge, late DI, setting conflict | AP13/14/19/20 and test_tesla |
| Phantom wheel presses, stale TACC cancellation, counter discontinuity | AP15-18 |
| First OEM steering blocked, invalid status, lease wrap, standby or AEB leak | TestTeslaCoexist |
| EPAS release tail, altered fault or RX frame, accelerator-held cruise edge or interrupted debounce | TestTeslaCoexist, autopark_check AP21, route 00000078--cbc67f8c86 offline replay |
| G8 owner changed by parking, drain or queue failure, plugin rule collision | test_tesla_long_owner_contract, test_xpilot_rule_data, long_owner_check |
| Onroad setting write, untranslated label | offroad_pages_check O21 and companion lang_zh_chs catalog |

Run the production parser/controller against compiled libsafety, both board
builds, MISRA, host CI and the plugin catalog checks separately. Offline tests
do not validate wire timing, harness availability, vehicle acceptance,
bootstub key policy, on-device rendering, actual parking or road behaviour.
Use a paired rollback image and keep automatic firmware guards in place.
