import json,os
D=os.path.dirname(os.path.abspath(__file__))
def test_screening():
 s=json.load(open(os.path.join(D,"screening.json")))
 assert s["pinned_pool_count"]==19 and s["pinned_route_count"]==9
 assert all("NVDA" not in r["route"] for r in s["pinned_routes"])
def test_bars_in_scan():
 src=open(os.path.join(D,"scan.py")).read()
 assert "never median" in src and "episodes" in src
if __name__=="__main__":
 test_screening(); test_bars_in_scan(); print("2/2 passed")
