import urllib.request,json,collections,statistics,pathlib,time
res={}
for chain,typ in [(8453,'Dutch_V3'),(1,'Dutch_V2')]:
  for status in ['filled','expired','open']:
    u=f'https://api.uniswap.org/v2/orders?orderStatus={status}&chainId={chain}&orderType={typ}&limit=50'
    req=urllib.request.Request(u,headers={'User-Agent':'verithread','Origin':'https://app.uniswap.org'})
    d=json.load(urllib.request.urlopen(req,timeout=20)); orders=d.get('orders',[])
    res[f'{chain}-{status}']=orders
    ex=collections.Counter((o.get('cosignerData') or {}).get('exclusiveFiller','?').lower() for o in orders)
    print(chain,status,len(orders),'created span sec', (max(o['createdAt'] for o in orders)-min(o['createdAt'] for o in orders)) if orders else 0)
    print(' exclusive top',ex.most_common(3))
    if status=='filled' and orders:
        ttf=[o['fillTimestamp']-o['createdAt'] for o in orders if o.get('fillTimestamp')]
        print(' time-to-fill sec median',statistics.median(ttf),'p90',sorted(ttf)[int(len(ttf)*.9)])
    time.sleep(0.3)
pathlib.Path.home().joinpath('workspace/verithread-core/chain-tournament/intent-solver/uniswapx_sample.json').write_text(json.dumps(res))
