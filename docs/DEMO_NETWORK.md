# Demonstration network

Proposed path is Pi → laptop integrated Wi-Fi hotspot → laptop application. The laptop's external USB Wi-Fi adapter may provide upstream Internet. Keep local demo operation available when upstream is disconnected. Use Ethernet between the Pi and laptop via an available supported connection as fallback.

On Day 0 a read-only `iw` query confirmed AP support on `wlp6s0`. AP mode was absent from the advertised modes for Realtek `wlxccbabdb46ec4` with its current driver. Confirm interface names before configuring the demo.

Hotspot connectivity is UNVERIFIED. During an approved session, create the local hotspot through the host's normal network tools, connect the verified Pi, and obtain the assigned address from the actual network setup. Verify association, address lease, SSH and preview/data access with and without upstream. Repeat over Ethernet when available. Keep network configuration and credentials on the devices and omit them from captured evidence and Git.
