"""Depth-one AOSP build-tools recovery for the isolated public build runner.
Protocol and full verifier from the preserved targeted acquisition candidate
14b170555c4e6ef3d046e597fabba2cd075f696475981adfda54816f1a091c0d.
Only the independent supervisor in andarium_v5_recover may start the transfer.
"""
import base64, dataclasses, hashlib, http.client, json, os, pathlib
import re, socket, ssl, struct, subprocess, time
P=pathlib.Path
MiB=1024**2; GiB=1024**3
CAP=2*GiB; STOP=7*GiB//4; BODY_CAP=3*GiB//2
HOST='android.googlesource.com'; PROJECT='/platform/prebuilts/build-tools'
REV='9b6c8c6a2f582a9d7817fd8275c8014959c60cc4'
ROOT='ea52996a4beaea187e897b10ce36bcb913b92e02'
INVENTORY_SHA='ec4bd373f8478dca24f4c2d6eeacfdb74c535d3662b5cab97897c021f642983e'
PARTIAL_SHA='7909a97ffe6396d39daec14966ecb086532086b6e1ed08dcbfe2bf8e77cff12d'
RAW_REPORT_SHA='bbf82ba102174a158d71cbf526d520fe887935fef86bbaf2284b662822bebf05'
REF_OID='0018ad1e20f62a4bb426908c9397ee1253954cd5'
REF_SHA='d4d0a193a653131def47e5f9e099dc089b1407d8936578def78080a6dce4876d'
HEX=re.compile(r'[0-9a-f]{40}\Z')
# Exact retained original 8298-byte inventory, embedded at package creation.
PARTIAL_B64='W3siYnl0ZXMiOjY0NDk1OTA4LCJvaWQiOiI0NTVkNzJiNjZkZjEzN2I2MTQ3NDhhY2NkMmU3YWYwZjJlYTc5N2RmIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA2NDQiLCJwYXRoIjoiY29tbW9uL2ZyYW1ld29yay9rdGZtdC5qYXIifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MzQ2NDczNDIsIm9pZCI6ImMxNWFjNDk2YmZlYTEwM2UwODE4NzE2MDhiYTYyMmVhNDRiNjY5NGYiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi9lZGl0X21vbml0b3IifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MzQ1MDkxMDcsIm9pZCI6IjJiNjkyNTVjNTRiNzcxYjU0OTFlMmRkNjM3MjZlMTFiZDE3ZWYyMGUiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi90b29sX2V2ZW50X2xvZ2dlciJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjozNDA0Njk0NCwib2lkIjoiOGYzYTczZGU2ZWFlMWQyMDlkMTUxN2I3OWFmZGU1NzY1YTdhZWIwNSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImRhcndpbi14ODYvYmluL3B5My1jbWQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6Mjk1OTg0NzIsIm9pZCI6ImRhMzViMjE5ZTk3MmM2MWZjODIwNmYwNDZkNmE3ZTE0MDQ5ZjU1MjIiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi9weTMtbGF1bmNoZXItYXV0b3J1bjY0In1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjI5NTk4NDE2LCJvaWQiOiI1MTE3NTkyZWU4Y2Q1OGVmNzAxNDc1NmUyNjI2YTBlMTBjY2ZjNzJjIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoiZGFyd2luLXg4Ni9iaW4vcHkzLWxhdW5jaGVyNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MjU3MDUzODQsIm9pZCI6ImIwNDYwZmQ2NGZiYTM0MTQ5NDJkZmFhYTQ2ZmNiYjI0NDcxODU2MzMiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYXNhbi9iaW4vbmluamEifSx7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYXNhbi9iaW4vbmluamEifV0sInJlZ3VsYXJfYWxpYXNlcyI6Mn0seyJieXRlcyI6MjM0Mzg2NzAsIm9pZCI6ImRiYzE0YTY1ZWZkODI2ZTJhNzhjY2Y2YWQyYWVkMTllMjNmMTg3OTciLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYmluL2VkaXRfbW9uaXRvciJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjoyMzQzNDM0Miwib2lkIjoiYzRmNWE0OWY2MTI2MmIwMzdlOTYyOTFjM2VmYmMxMmI3N2MwY2Q0OCIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4X211c2wteDg2L2Jpbi9lZGl0X21vbml0b3IifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MjMzMDA0MzUsIm9pZCI6IjJjY2JkNzYwYTNmN2E4NDk0OWU2MzY5YzhlYjNlNWE4YjQ5YTM4OTAiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYmluL3Rvb2xfZXZlbnRfbG9nZ2VyIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjIzMjk2MTA3LCJvaWQiOiIxOGRmYWVmMjljNDczZjQ1MGQ3OTRkOGU3YWJlOTk4MThkNGNkZjM2IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYmluL3Rvb2xfZXZlbnRfbG9nZ2VyIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjIyODQwNDM4LCJvaWQiOiI3NTRmNTgyNTNkMDJkYzFhOGViNjUyZjkwOGIwNzI1YzAzMjA1NWNiIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgtYXJtNjQvYmluL2VkaXRfbW9uaXRvciJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjoyMjgzODI3Miwib2lkIjoiNGI1MDNjYTJmZmRiOTY4NzJhNDBkYzQ3ZDI0ZWMwMjhjZGNkYjEwMSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LXg4Ni9iaW4vcHkzLWNtZCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjoyMjgzMzkzNiwib2lkIjoiMWEzNWNmYTY4NmU3MDM2YTkwNWVlYzVjN2UyYjRkYzk0MzQzZThhOSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4X211c2wteDg2L2Jpbi9weTMtY21kIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjIyNzAyMjAzLCJvaWQiOiI0ODU4MzQxMDdmMzUzNWZiYjJjY2QyODRmYzY0MTQyY2M4ZjJjZjhhIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgtYXJtNjQvYmluL3Rvb2xfZXZlbnRfbG9nZ2VyIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjIyMjQwMTEyLCJvaWQiOiIxNmE5NmQ5NmU4N2MwYTZlZDlhOGUyYjU0YjlmZTgwNTYxNGZmMzFiIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgtYXJtNjQvYmluL3B5My1jbWQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTgzODk4MDAsIm9pZCI6IjI3YWQ3ZmRkMGExOWQ3OWI5ZWQ2Y2I2YTBjYjEyZjJkMDk2NzBiMzEiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYmluL3B5My1sYXVuY2hlci1hdXRvcnVuNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTgzODk3NDQsIm9pZCI6ImEyZmIxN2M3ZWZjZjcyZjU4MzNlMjk3NmMzY2M5MjZmMTU3ZWVhNGQiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYmluL3B5My1sYXVuY2hlcjY0In1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjE4Mzg1NDcyLCJvaWQiOiI2ZDAyYTA2OGE1Nzc0MjAzZDE0MWYzYTU4ZWE0N2I2ZWQ2ZmUxOGM2IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYmluL3B5My1sYXVuY2hlci1hdXRvcnVuNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTgzODU0MDgsIm9pZCI6IjI0Y2VkMDc3YmJiYmUwMjc5NzcwYTVjM2Y1MjM1ZmEyMDc4MzdlYTgiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eF9tdXNsLXg4Ni9iaW4vcHkzLWxhdW5jaGVyNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTc3OTE1ODQsIm9pZCI6Ijk5MDczYzRlNDQyYzBlN2RhMTA0MWQ3NzJiNGI1NTc1ZTAzZjE1ZTAiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC1hcm02NC9iaW4vcHkzLWxhdW5jaGVyNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTc3OTE1NjgsIm9pZCI6ImM0Y2JiYWQxZDVlZGJiNTQ2MzU5YTcwYzU3OTdjODlhMDdjMjk4ZDMiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC1hcm02NC9iaW4vcHkzLWxhdW5jaGVyLWF1dG9ydW42NCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjoxNjY2MjQ2NCwib2lkIjoiNDA1OTYyOWI3M2RkZjZkYTM1ODczOWQ0MTRkNTI3ZmUzNTQwZTY2ZSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LXg4Ni9hc2FuL2Jpbi9haWRsIn0seyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4X211c2wteDg2L2FzYW4vYmluL2FpZGwifV0sInJlZ3VsYXJfYWxpYXNlcyI6Mn0seyJieXRlcyI6MTY0NTA4MzIsIm9pZCI6IjYwZmJiMGQ2ZmU3M2ZmYWQ1M2I4Mjk3N2QxMmU5NTE5MzhiZWRjZDEiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi9nb19leHRyYWN0b3IifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTYzNjM0NTYsIm9pZCI6IjdhYTkxYTg3ZjA4MzViNDNkODZkZjdjOThiZGJlMzBkNTlkY2NhNzYiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eF9tdXNsLXg4Ni9iaW4vcHkzLWxhdW5jaGVyLXN0YXRpYzY0In1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjE2MzYzMzc2LCJvaWQiOiI0YzhjY2U3MWJiMDE4MDgxMGNkZTExNmMwYjIzOTNlZGQ3OWQxODk0IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYmluL3B5My1sYXVuY2hlci1hdXRvcnVuLXN0YXRpYzY0In1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjE2Mjc3NjE0LCJvaWQiOiI3MmIwMzU0MmU2MjJlZmVhMjA0NWQzNGUwN2U1NDk2OWZhZWMyZDAyIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgteDg2L2Jpbi9nb19leHRyYWN0b3IifSx7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYmluL2dvX2V4dHJhY3RvciJ9XSwicmVndWxhcl9hbGlhc2VzIjoyfSx7ImJ5dGVzIjoxNTc1Mzg2NCwib2lkIjoiMjQ2NGQ0Yjc0MjlmYzAwZmZjMTMwOTBhMGIyNGZmMzI1YzMyZjczYyIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LWFybTY0L2Jpbi9weTMtbGF1bmNoZXItYXV0b3J1bi1zdGF0aWM2NCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjoxNTc1Mzc3Niwib2lkIjoiNTQ4MDFkMDQ0ZWRlMzFhZGRhNDU3MWI1MTc2MjI3MTQ0MWIxMjA4ZiIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LWFybTY0L2Jpbi9weTMtbGF1bmNoZXItc3RhdGljNjQifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6MTE5Njg1MjAsIm9pZCI6IjdjMjU4MmEyODJjNjgyMzU2YWFhM2E0M2Q2NzY1OWYyMThkMDcwOTQiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi9vcGVuc3NsIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjg1NzcxNDQsIm9pZCI6ImM0N2YwZGE3YmNkNGU5NDYwYjJjMzJmODY0ZjgxYWFjNjNkYjIzNzIiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJkYXJ3aW4teDg2L2Jpbi9ibG9hdHkifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6ODU0NDc0MCwib2lkIjoiMjQxYmQ0ZGFhODQxOTFkNDI1MzRiMmNiOTkzM2Y4ZDU2ZGYwNWJmNSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNjQ0IiwicGF0aCI6InN5c3Jvb3RzL2FhcmNoNjQtdW5rbm93bi1saW51eC1tdXNsL2xpYi9saWJjLmEifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6ODA4MTU0MCwib2lkIjoiZjA4NTk2ZTk1ZDMyYmZkMWRjMzc3NTQxMWE1M2RkOTUwNDcyMjBmMiIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNjQ0IiwicGF0aCI6InN5c3Jvb3RzL3g4Nl82NC11bmtub3duLWxpbnV4LW11c2wvbGliL2xpYmMuYSJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjo3OTI0ODMyLCJvaWQiOiI3YTBkZjhkNmUwODliOTRkZTAzYmI5MGE3NDRiNTkyNTNhMDdjMGQ5IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoiZGFyd2luLXg4Ni9iaW4vcnVzdF9wcm9qZWN0X3RvX2t6aXAifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6NzkyMzIwMCwib2lkIjoiYWY1ZTg1YTFjMWIwNGJhNGM3NDAyZWVhNzc0MDA2MTkzOTc0NDg4NSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LXg4Ni9iaW4vcnVzdF9wcm9qZWN0X3RvX2t6aXAifSx7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYmluL3J1c3RfcHJvamVjdF90b19remlwIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjJ9LHsiYnl0ZXMiOjc2MTk0MTYsIm9pZCI6IjU4Y2Q1MWQ5Yjc1NjFhZjAyMTQ5NGI2M2MwMThmNTFmYmFmZTVhMDEiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eF9tdXNsLXg4Ni9iaW4vb3BlbnNzbCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjo3NjAwODQwLCJvaWQiOiIxNjViMzE3MjQ0OTdiZGRiMmJlMDJmZGVjYzdjMDNiYTIwMTM2YzQ0IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgteDg2L2Jpbi9vcGVuc3NsIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjc0OTEwMjQsIm9pZCI6ImUwNGE3ZDFlZGVlZWU0ZWI2NzE0NTA1N2EwNDVhMGE5ZWE3OWE3M2MiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYXNhbi9iaW4vdG95Ym94In0seyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4X211c2wteDg2L2FzYW4vYmluL3RveWJveCJ9XSwicmVndWxhcl9hbGlhc2VzIjoyfSx7ImJ5dGVzIjo3NDM4NzI4LCJvaWQiOiI0OTcyMTU1Y2Y5OTJiZWQ5YmNkM2EwMWQ1MzdmODExOTc1YTFmYzg5IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXgteDg2L2Jpbi9rb3RsaW5jX2V4dHJhY3RvciJ9LHsibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eF9tdXNsLXg4Ni9iaW4va290bGluY19leHRyYWN0b3IifV0sInJlZ3VsYXJfYWxpYXNlcyI6Mn0seyJieXRlcyI6NzQzNjY0MCwib2lkIjoiMDE2MDM2MDJhYTUzZjE3MGQxYmNhNTkzYjBiMmVkNjkyYTg0ZTY1ZCIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImRhcndpbi14ODYvYmluL2tvdGxpbmNfZXh0cmFjdG9yIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjY5NTExODQsIm9pZCI6IjVkNzM4NDY5NThlMDVkODY5MmQxNTQ4ZjdjMzM1M2RkNDJlM2U0NzAiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC1hcm02NC9iaW4vb3BlbnNzbCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjo2NTYyNzkyLCJvaWQiOiI5NWRjYTdkYTQxMDdjY2QxNmQ0MmQxMjQyYzc2YzVlMjZjYjI2MWY2IiwicGF0aHMiOlt7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoiZGFyd2luLXg4Ni9iaW4vYWlkbCJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfSx7ImJ5dGVzIjo2NDIzNDU2LCJvaWQiOiIzM2VlYzU2MTc1MWRhZjUxMGFhZTYyYjU2ODg5MTk4MTc5YTg3YjkzIiwicGF0aHMiOlt7Im1vZGUiOiIxMDA2NDQiLCJwYXRoIjoic3lzcm9vdHMvYXJtLXVua25vd24tbGludXgtbXVzbGVhYmloZi9saWIvbGliYy5hIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjYxMDA2OTYsIm9pZCI6ImI3OTU3ODhmNDZlMTE1ZThjMjdiNTNhNDQ1OGMxOWNiMDhlMjdhMjgiLCJwYXRocyI6W3sibW9kZSI6IjEwMDY0NCIsInBhdGgiOiJjb21tb24vZnJhbWV3b3JrL2phdmFjX2V4dHJhY3Rvci5qYXIifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6NjAzNTM2OCwib2lkIjoiZGQ0YzgwZTgxZTY5OGQ2NDc4NDVkNjBkMDQ5MjIwZGJiN2QwZDczZCIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImRhcndpbi14ODYvYmluL2hpZGwtZ2VuIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjYwMzI4ODgsIm9pZCI6ImY1NjFhZGQ0MTA5ZDFmZTlkYzgwOWM2ZTFlMzBkY2EyMDMyNzRmMjciLCJwYXRocyI6W3sibW9kZSI6IjEwMDY0NCIsInBhdGgiOiJzeXNyb290cy9pNjg2LXVua25vd24tbGludXgtbXVzbC9saWIvbGliYy5hIn1dLCJyZWd1bGFyX2FsaWFzZXMiOjF9LHsiYnl0ZXMiOjU4ODIxNTIsIm9pZCI6Ijc3ZDY3ZWJmM2U5ZjBjMzc1NGI2NjcxYTFlOTk1MzRiM2I0OGMzNjAiLCJwYXRocyI6W3sibW9kZSI6IjEwMDc1NSIsInBhdGgiOiJsaW51eC14ODYvYXNhbi9iaW4vY2thdGkifSx7Im1vZGUiOiIxMDA3NTUiLCJwYXRoIjoibGludXhfbXVzbC14ODYvYXNhbi9iaW4vY2thdGkifV0sInJlZ3VsYXJfYWxpYXNlcyI6Mn0seyJieXRlcyI6NTc1OTYwMywib2lkIjoiMGRiZmFlZDViMGQ5NjE0YjA5MDRhMWZkNTVlNzU4ZTVjZTI5NDlmNyIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNjQ0IiwicGF0aCI6ImNvbW1vbi9mcmFtZXdvcmsvdHVyYmluZS5qYXIifV0sInJlZ3VsYXJfYWxpYXNlcyI6MX0seyJieXRlcyI6NTc1ODM2MSwib2lkIjoiMTExMDhkN2Y5MTUxNDg4YTg2ZjRhYTNmMzg5MzcxOTkzNGM2ZjdlNiIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4LXg4Ni9iaW4vcnVuZXh0cmFjdG9yIn0seyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImxpbnV4X211c2wteDg2L2Jpbi9ydW5leHRyYWN0b3IifV0sInJlZ3VsYXJfYWxpYXNlcyI6Mn0seyJieXRlcyI6NTcwNTI0OCwib2lkIjoiMDcyMmNmZmUzMjcxMmQyODRkZGQzZTA0ZGNiMWQzNDM4MWYyMGZkYSIsInBhdGhzIjpbeyJtb2RlIjoiMTAwNzU1IiwicGF0aCI6ImRhcndpbi14ODYvYmluL3J1bmV4dHJhY3RvciJ9XSwicmVndWxhcl9hbGlhc2VzIjoxfV0K'

class Rejected(RuntimeError): pass

def need(condition, message):
    if not condition: raise Rejected(message)

def left(end):
    t=end-time.monotonic()
    if t<=0: raise TimeoutError('absolute deadline')
    return t

def sha(data): return hashlib.sha256(data).hexdigest()

def git_oid(kind,data):
    return hashlib.sha1(kind.encode()+b' '+str(len(data)).encode()+b'\0'+data).hexdigest()

@dataclasses.dataclass(frozen=True)
class Pins:
    rev:str; root:str; count:int; trees:int; entries:int; metadata_bytes:int
    total:int; maximum:int; inventory_sha:str
    reference:str; reference_sha:str; reference_size:int
    partial:tuple=()

def production_pins():
    raw=base64.b64decode(PARTIAL_B64,validate=True)
    need(len(raw)==8298 and sha(raw)==PARTIAL_SHA,'original partial inventory drift')
    rows=json.loads(raw)
    need(len(rows)==50 and len({r['oid'] for r in rows})==50,'partial pins drift')
    return Pins(REV,ROOT,2490,383,7583,283815,1080927065,64495908,INVENTORY_SHA,
                REF_OID,REF_SHA,19,tuple(rows))

GIT_ENV={'PATH':'/usr/bin:/bin','LANG':'C','LC_ALL':'C','HOME':'/nonexistent',
         'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_SYSTEM':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1','GIT_ALLOW_PROTOCOL':'file',
         'GIT_OPTIONAL_LOCKS':'0','GIT_NO_REPLACE_OBJECTS':'1'}

def git(repo,*args,end):
    return subprocess.check_output(['git','-C',str(repo),'-c','core.hooksPath=/dev/null',*args],
                                   env=GIT_ENV,timeout=left(end),stderr=None)

def exact(stream,n):
    need(0<=n<=4*MiB,'read request outside bounded parser')
    b=bytearray()
    while len(b)<n:
        chunk=stream.read(n-len(b))
        need(chunk,'unexpected EOF')
        b.extend(chunk)
    return bytes(b)

class Body:
    def __init__(self,stream,cap): self.stream=stream; self.cap=cap; self.count=0
    def read(self,n):
        need(type(n) is int and 0<=n<=4*MiB,'body read bound')
        b=self.stream.read(min(n,self.cap-self.count+1))
        self.count+=len(b)
        need(self.count<=self.cap,'response exceeded body allowance')
        return b

def packet(stream):
    h=exact(stream,4)
    need(re.fullmatch(b'[0-9a-fA-F]{4}',h),'malformed pkt-line')
    n=int(h,16)
    if n in (0,1,2): return n
    need(4<n<=65520,'invalid pkt-line size')
    return exact(stream,n-4)

def pkt(b): return f'{len(b)+4:04x}'.encode()+b

def capabilities(body):
    need(packet(body) in (b'version 2',b'version 2\n'),'server did not offer protocol v2')
    caps={}
    while True:
        p=packet(body)
        if p==0: break
        need(isinstance(p,bytes),'invalid capability separator')
        k,_,v=p.rstrip(b'\n').partition(b'=')
        need(k not in caps,'duplicate capability')
        caps[k]=v
    need(not body.read(1),'extra capability response')
    need(b'fetch' in caps and b'shallow' in caps[b'fetch'].split(),'shallow fetch not supported')
    need(caps.get(b'object-format',b'sha1')==b'sha1','object format mismatch')
    return caps

def request(rev):
    need(HEX.fullmatch(rev),'invalid revision')
    # One wanted commit; no filter, thin-pack, packfile URI, refs, tags or have.
    return pkt(b'command=fetch\n')+b'0001'+b''.join(pkt(x) for x in
        (b'no-progress\n',b'ofs-delta\n',b'want '+rev.encode()+b'\n',b'deepen 1\n',b'done\n'))+b'0000'

def receive_pack(body,dest,pins):
    p=packet(body); shallow=False
    if p in (b'shallow-info',b'shallow-info\n'):
        need(packet(body) in (b'shallow '+pins.rev.encode(),b'shallow '+pins.rev.encode()+b'\n'),'unexpected shallow boundary')
        need(packet(body)==1,'unexpected shallow-info records')
        shallow=True; p=packet(body)
    need(p in (b'packfile',b'packfile\n'),'unexpected fetch response section')
    digest=hashlib.sha256(); total=0; hdr=bytearray(); progress=0; pack_count=None
    with dest.open('xb') as f:
        while True:
            q=packet(body)
            if q==0: break
            need(isinstance(q,bytes) and len(q)>0,'invalid sideband packet')
            if q[0]==2:
                progress+=len(q)-1; need(progress<=MiB,'progress allowance exceeded'); continue
            need(q[0]==1,'server error or unexpected sideband')
            data=q[1:]; total+=len(data); need(total<=BODY_CAP,'pack allowance exceeded')
            if len(hdr)<12:
                hdr.extend(data[:12-len(hdr)])
                if len(hdr)==12:
                    magic,version,pack_count=struct.unpack('>4sII',hdr)
                    need(magic==b'PACK' and version in (2,3) and 1<=pack_count<=pins.count+pins.trees+1,
                         'pack header exceeds exact project scope')
            f.write(data); digest.update(data)
        f.flush(); os.fsync(f.fileno())
    need(len(hdr)==12 and total>=32,'truncated pack')
    tail=body.read(4)
    need(tail in (b'',b'0002') and (not tail or not body.read(1)),'unexpected response tail')
    return {'pack_bytes':total,'pack_sha256':digest.hexdigest(),'pack_objects':pack_count,
            'shallow':shallow,'protocol_response_bytes':body.count,'progress_bytes':progress}

class Batch:
    def __init__(self,repo,end):
        self.end=end
        self.p=subprocess.Popen(['git','-C',str(repo),'cat-file','--batch'],env=GIT_ENV,
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    def read(self,oid,kind,cap,retain=False):
        left(self.end); need(HEX.fullmatch(oid),'invalid object id')
        self.p.stdin.write(oid.encode()+b'\n'); self.p.stdin.flush()
        h=self.p.stdout.readline(200).split()
        need(len(h)==3 and h[0]==oid.encode() and h[1]==kind.encode() and h[2].isdigit(),
             'missing or unexpected object '+oid)
        size=int(h[2]); need(size<=cap,'object outside pinned size bound')
        a=hashlib.sha1(kind.encode()+b' '+str(size).encode()+b'\0'); b=hashlib.sha256(); result=bytearray()
        remain=size
        while remain:
            left(self.end); chunk=exact(self.p.stdout,min(remain,MiB)); remain-=len(chunk)
            a.update(chunk); b.update(chunk)
            if retain: result.extend(chunk)
        need(exact(self.p.stdout,1)==b'\n' and a.hexdigest()==oid,'raw Git object hash mismatch')
        return size,b.hexdigest(),bytes(result)
    def close(self):
        try: self.p.stdin.close()
        finally:
            try: self.p.wait(timeout=2)
            except subprocess.TimeoutExpired: self.p.kill(); self.p.wait()
            self.p.stdout.close()


def verify_repository(repo,pins,end):
    batch=Batch(repo,end)
    paths={}; tree_ids=set(); blob_ids=set(); tree_instances=0; entry_count=0; meta=0
    try:
        n,commit_sha,commit=batch.read(pins.rev,'commit',65536,True); meta+=n
        need(commit.split(b'\n',1)[0]==b'tree '+pins.root.encode(),'commit root differs')
        parents=[x for x in commit.split(b'\n\n',1)[0].splitlines() if x.startswith(b'parent ')]
        shallow=repo/'shallow'
        need((shallow.read_bytes()==pins.rev.encode()+b'\n') if parents else not shallow.exists(),
             'depth-one history boundary differs')
        def walk(oid,prefix,depth):
            nonlocal tree_instances,entry_count,meta
            need(depth<=65,'tree depth exceeded')
            tree_instances+=1; need(tree_instances<=pins.trees,'too many directory instances')
            size,_,raw=batch.read(oid,'tree',4*MiB,True); meta+=size
            need(meta<=pins.metadata_bytes,'metadata bound exceeded'); tree_ids.add(oid)
            pos=0; prev=None; names=set()
            while pos<len(raw):
                z=raw.index(b'\0',pos); mode,name=raw[pos:z].split(b' ',1)
                need(z+21<=len(raw) and name and name not in (b'.',b'..') and b'/' not in name and name not in names,
                     'invalid tree name or framing')
                names.add(name); ident=raw[z+1:z+21].hex(); pos=z+21
                need(mode in (b'40000',b'100644',b'100755',b'120000',b'160000'),'invalid tree mode')
                order=name+(b'/' if mode==b'40000' else b'\0')
                need(prev is None or prev<order,'noncanonical tree order'); prev=order
                path=(prefix+name).decode('utf-8','strict'); entry_count+=1
                need(entry_count<=pins.entries,'too many tree entries')
                if mode==b'40000': walk(ident,prefix+name+b'/',depth+1)
                elif mode!=b'160000': paths[path]=(ident,mode.decode()); blob_ids.add(ident)
        walk(pins.root,b'',0)
        ids=sorted(blob_ids); inv=sha(('\n'.join(ids)+'\n').encode())
        need((len(ids),tree_instances,entry_count,meta,inv)==(pins.count,pins.trees,pins.entries,pins.metadata_bytes,pins.inventory_sha),
             'complete historical object inventory differs')
        target='sysroots/aarch64-unknown-linux-musl/include/bits/ipcstat.h'
        need(paths.get(target) in ((pins.reference,'100644'),(pins.reference,'100755')),'pinned reference path differs')
        known={r['oid']:r for r in pins.partial}; rows=[]; total=0; largest=0
        for oid in ids:
            size,h,_=batch.read(oid,'blob',pins.maximum); total+=size; largest=max(largest,size)
            need(total<=pins.total,'decoded total exceeds pin')
            if oid in known:
                r=known[oid]; need(size==r['bytes'],'historical object size differs')
                for alias in r['paths']:
                    need(paths.get(alias['path'])==(oid,alias['mode']),'historical path or mode differs')
            if oid==pins.reference: need((size,h)==(pins.reference_size,pins.reference_sha),'reference content differs')
            rows.append({'oid':oid,'bytes':size,'sha256':h})
        need(pins.reference in blob_ids and set(known)<=blob_ids,'pinned objects absent')
        need((total,largest)==(pins.total,pins.maximum),'historical decoded size differs')
    finally: batch.close()
    # Independently enumerate the complete actual object store, not just the reachable set.
    actual=git(repo,'cat-file','--batch-all-objects','--batch-check=%(objectname)',end=end).decode().splitlines()
    need(len(actual)==len(set(actual)) and set(actual)==blob_ids|tree_ids|{pins.rev},'extra or missing packed objects')
    git(repo,'fsck','--full','--strict','--no-reflogs',end=end)
    return {'revision':pins.rev,'root':pins.root,'commit_sha256':commit_sha,'unique_blobs':len(ids),
            'tree_instances':tree_instances,'unique_trees':len(tree_ids),'entries':entry_count,
            'metadata_bytes':meta,'inventory_sha256':inv,'logical_blob_bytes':total,'largest_blob':largest,
            'actual_objects':len(actual),'reference_verified':True,'historical_aliases_verified':len(known),
            'blobs':rows,'native_git_fsck':'PASS'}


def index_and_verify(work,pack,pins,transport,end):
    repo=work/'recovered.git'; repo.mkdir(mode=0o700)
    git(repo,'-c','init.defaultBranch=recovered','init','--bare','--object-format=sha1','--template=',end=end)
    if transport['shallow']: (repo/'shallow').write_bytes(pins.rev.encode()+b'\n')
    h=git(repo,'index-pack','--strict',str(pack),end=end).decode().strip()
    need(HEX.fullmatch(h),'unexpected index-pack receipt')
    dst=repo/'objects'/'pack'/('pack-'+h)
    pack.rename(dst.with_suffix('.pack')); pack.with_suffix('.idx').rename(dst.with_suffix('.idx'))
    git(repo,'update-ref','refs/heads/recovered',pins.rev,end=end)
    git(repo,'symbolic-ref','HEAD','refs/heads/recovered',end=end)
    result=verify_repository(repo,pins,end)
    need(result['actual_objects']==transport['pack_objects'],'pack entry count differs from verified object store')
    result['pack_git_checksum']=h
    return result

class SingleHTTPS(http.client.HTTPSConnection):
    """No implicit DNS fallback, proxy, redirect or reconnect; one socket per request."""
    def __init__(self,host,ip,port,ctx,end,socket_receipts):
        super().__init__(host,port=port,timeout=min(30,left(end)),context=ctx)
        self.ip=ip; self.end=end; self.receipts=socket_receipts; self.used=False
    def connect(self):
        need(not self.used,'connection retry rejected'); self.used=True
        raw=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        try:
            raw.settimeout(min(90,left(self.end)))
            raw.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,65536)
            raw.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,65536)
            need(hasattr(socket,'TCP_WINDOW_CLAMP'),'TCP window observer unavailable')
            raw.setsockopt(socket.IPPROTO_TCP,socket.TCP_WINDOW_CLAMP,65536)
            def snapshot(s):
                out={'rcvbuf':s.getsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF),
                     'sndbuf':s.getsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF),
                     'window_clamp':s.getsockopt(socket.IPPROTO_TCP,socket.TCP_WINDOW_CLAMP)}
                need(0<out['rcvbuf']<=262144 and 0<out['sndbuf']<=262144 and 0<out['window_clamp']<=65536,
                     'local socket pending-exposure envelope not supported: '+repr(out))
                return out
            before=snapshot(raw)
            self._context.register(raw)
            raw.connect((self.ip,self.port)); self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
            # Linux may adjust the clamp during the TCP/TLS handshake. Reapply
            # the requested limit and verify readback before sending HTTP.
            handshake_clamp=self.sock.getsockopt(socket.IPPROTO_TCP,socket.TCP_WINDOW_CLAMP)
            need(0<handshake_clamp<=262144,'handshake local window envelope exceeded')
            self.sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_WINDOW_CLAMP,65536)
            after=snapshot(self.sock); self.receipts.append({'before':before,'handshake_window_clamp':handshake_clamp,'after':after,'tls':self.sock.version()})
        except BaseException:
            raw.close()
            if self.sock is not None: self.sock.close(); self.sock=None
            raise


def response(conn,method,path,kind,data,cap):
    headers={'Git-Protocol':'version=2','Accept-Encoding':'identity','Connection':'close',
             'User-Agent':'Andarium-pinned-recovery/1','Accept':kind}
    if data is not None: headers['Content-Type']='application/x-git-upload-pack-request'
    conn.request(method,path,body=data,headers=headers)
    r=conn.getresponse(); need(r.status==200,'HTTP '+str(r.status)+'; no retry or redirect')
    need(r.headers.get_content_type()==kind,'unexpected Git service content type')
    need(r.headers.get('Content-Encoding','identity').lower()=='identity','compressed HTTP response rejected')
    te=r.headers.get_all('Transfer-Encoding',[]); cl=r.headers.get_all('Content-Length',[])
    need(len(te)<=1 and len(cl)<=1 and not(te and cl),'ambiguous response framing')
    if te: need(te[0].lower()=='chunked','unsupported response framing')
    if cl: need(cl[0].isdigit() and int(cl[0])<=cap,'declared body exceeds allowance')
    return Body(r,cap)


def fetch_http(work,pins,end,*,host,project,ip,port,ctx,before_pack=None):
    records=[]; pack=work/'incoming.pack'
    c=SingleHTTPS(host,ip,port,ctx,end,records)
    try:
        b=response(c,'GET',project+'/info/refs?service=git-upload-pack','application/x-git-upload-pack-advertisement',None,65536)
        capabilities(b); cap_bytes=b.count
    finally: c.close()
    if before_pack is not None:
        before_pack({'capability_bytes':cap_bytes,'connection':records[0],'https_requests':1})
    left(end)
    c=SingleHTTPS(host,ip,port,ctx,end,records)
    try:
        b=response(c,'POST',project+'/git-upload-pack','application/x-git-upload-pack-result',request(pins.rev),BODY_CAP)
        transport=receive_pack(b,pack,pins)
    finally: c.close()
    need(len(records)==2,'unexpected number of HTTPS connections')
    transport.update({'capability_bytes':cap_bytes,'connections':records,'https_requests':2})
    return transport
