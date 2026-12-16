import json
import os
import sys

# Stand-in for fpcalc: FAKE_FPCALC_MODE "fail" exits with an error, anything else prints a fingerprint; the arguments go to FAKE_FPCALC_LOG


def main() -> None:
    log_path = os.environ.get("FAKE_FPCALC_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(sys.argv[1:]) + "\n")

    if os.environ.get("FAKE_FPCALC_MODE") == "fail":
        print("ERROR: Error decoding audio frame", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"duration": 215.4, "fingerprint": "AQADtEyUaFEUHcKT"}))


main()
