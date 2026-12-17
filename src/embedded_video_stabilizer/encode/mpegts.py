"""The Phase 3B low-delay MPEG-TS/UDP profile."""

PACKET_SIZE = 1316
TRANSPORT_OPTIONS = ("-flush_packets", "1", "-muxdelay", "0", "-muxpreload", "0",
                     "-mpegts_flags", "+resend_headers")
