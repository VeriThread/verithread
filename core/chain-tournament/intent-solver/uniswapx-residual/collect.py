import urllib.request,urllib.error,json,pathlib,time,sys
out=pathlib.Path.home()/"workspace/verithread-core/chain-tournament/intent-solver/uniswapx-residual/orders.json"
seen={}
if out.exists(): seen=json.loads(out.read_text())
# seed with prior sample
prior=json.loads(pathlib.Path.home().joinpath('workspace/verithread-core/chain-tournament/intent-solver/uniswapx_sample.json').read_text())
for k,v in prior.items():
    for o in v: seen[o['orderHash']]=o
minutes=float(sys.argv[1]) if len(sys.argv)>1 else 10
end=time.time()+minutes*60; polls=0
while time.time()<end:
    for chain,typ in [(8453,'Dutch_V3'),(1,'Dutch_V2')]:
        for status in ['open','filled','expired']:
            u=f'https://api.uniswap.org/v2/orders?orderStatus={status}&chainId={chain}&orderType={typ}&limit=50'
            req=urllib.request.Request(u,headers={'User-Agent':'verithread-research','Origin':'https://app.uniswap.org'})
            try:
                d=json.load(urllib.request.urlopen(req,timeout=20))
            except urllib.error.HTTPError as e:
                print('HTTP',e.code,chain,status,flush=True)
                if e.code==429: out.write_text(json.dumps(seen)); sys.exit('429 stop provider')
                continue
            except Exception as e:
                print('ERR',chain,status,e,flush=True); continue
            for o in d.get('orders',[]): seen[o['orderHash']]=o
            time.sleep(0.3)
    polls+=1
    out.write_text(json.dumps(seen))
    print(polls,'unique orders',len(seen),flush=True)
    if time.time()+25<end: time.sleep(25)
print('done',polls,len(seen))
