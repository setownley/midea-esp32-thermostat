import asyncio
import getpass
import sys

from msmart.cloud import CloudError, SmartHomeCloud
from msmart.discover import Discover
from msmart.lan import Security

SERVERS = [
    "https://mp-prod.appsmb.com",
    "https://mp-us-prod.appsmb.com",
    "https://mp-eu-prod.appsmb.com",
    "https://mp-sg-prod.appsmb.com",
    "https://mp-au-prod.appsmb.com",
]


async def main(host: str) -> None:
    dev = await Discover.discover_single(host, auto_connect=False)
    if dev is None:
        print(f"No device answered at {host}.")
        return
    device_id = dev.id
    print(f"Device found: id = {device_id}, type = {dev.type}")

    account = input("SmartHome email: ").strip()
    password = getpass.getpass("SmartHome password: ")

    for server in SERVERS:
        print(f"\nTrying {server} ...")
        cloud = SmartHomeCloud(account=account, password=password)
        cloud._base_url = server
        try:
            await cloud.login()
        except CloudError as e:
            print(f"  login failed: {e}")
            continue
        except Exception as e:
            print(f"  could not reach server: {type(e).__name__}")
            continue

        print("  Login OK.")
        for order in ("little", "big"):
            udpid = Security.udpid(device_id.to_bytes(6, order)).hex()
            try:
                token, key = await cloud.get_token(udpid)
            except CloudError as e:
                print(f"  [{order}-endian] no token: {e}")
                continue
            print("\nSUCCESS - save these somewhere safe:")
            print(f"  Server = {server}")
            print(f"  ID     = {device_id}")
            print(f"  Host   = {host}")
            print(f"  Token  = {token}")
            print(f"  Key    = {key}")
            return
        print("  Logged in, but no token for this device on this server.")

    print("\nNo server returned a token.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: py get_midea_token.py <AC_IP_ADDRESS>")
        sys.exit(1)
    asyncio.run(main(sys.argv[1]))
