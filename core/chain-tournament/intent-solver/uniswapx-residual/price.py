import urllib.request,urllib.error,json,pathlib,time,statistics,collections,math,sys
BASE=pathlib.Path.home()/"workspace/verithread-core/chain-tournament/intent-solver/uniswapx-residual"
CHAINS={8453:{'rpc':'https://mainnet.base.org','quoter':'0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a','usdc':'0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913','weth':'0x4200000000000000000000000000000000000006','buffer':0.25},
1:{'rpc':'https://eth.drpc.org','quoter':'0x61fFE014bA17989E743c5F6cB21bF9697530B21e','usdc':'0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48','weth':'0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2','buffer':1.0}}
ZERO='0x0000000000000000000000000000000000000000'
cache={}
def rpc(chain,method,params,tries=3):
    key=(chain,method,json.dumps(params))
    if key in cache: return cache[key]
    for i in range(tries):
        try:
            req=urllib.request.Request(CHAINS[chain]['rpc'],data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(),headers={'Content-Type':'application/json','User-Agent':'verithread-research'})
            r=json.load(urllib.request.urlopen(req,timeout=12))
            if 'error' in r: cache[key]=None; return None
            cache[key]=r['result']; return r['result']
        except urllib.error.HTTPError as e:
            if e.code==429: raise SystemExit(f'429 stop {chain}')
            time.sleep(1.5*(i+1))
        except Exception:
            time.sleep(1.5*(i+1))
    cache[key]=None; return None
def enc_addr(a): return a.lower().replace('0x','').rjust(64,'0')
def enc_int(n): return hex(int(n))[2:].rjust(64,'0')
def quote(chain,token_in,token_out,amount,block,exact_out=False):
    if amount<=0: return 0
    if token_in.lower()==token_out.lower(): return amount
    best=None
    for fee in (500,3000,100,10000):
        if best is not None and fee in (100,10000): continue
        sel='0xbd21704a' if exact_out else '0xc6a5026a'
        data=sel+enc_addr(token_in)+enc_addr(token_out)+enc_int(amount)+enc_int(fee)+enc_int(0)
        r=rpc(chain,'eth_call',[{'to':CHAINS[chain]['quoter'],'data':data},hex(block)])
        if r and len(r)>66:
            v=int(r[2:66],16)
            if v>0 and (best is None or (v<best if exact_out else v>best)): best=v
        time.sleep(0.12)
    return best
STABLES={'0x833589fcd6edb6e08f4c7c32d4f71b54bda02913':6,'0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48':6,'0xdac17f958d2ee523a2206206994597c13d831ec7':6,'0x6b175474e89094c44da98b954eedeac495271d0f':18,'0x50c5725949a6f0c72e6c4a641f24049a917db0ce':6}
def usd_value_in(chain,token,amount,block):
    if token.lower() in STABLES: return amount/10**STABLES[token.lower()]
    if amount<=10**6: return 0.0
    if token.lower()==ZERO: token=CHAINS[chain]['weth']
    q=quote(chain,token,CHAINS[chain]['usdc'],amount,block)
    return None if q is None else q/1e6
def usd_cost_out(chain,token,amount,block):
    """USDC needed to buy amount of token (exact-out quoter)."""
    if token.lower() in STABLES: return amount/10**STABLES[token.lower()]
    if token.lower()==ZERO: token=CHAINS[chain]['weth']
    if token.lower()==CHAINS[chain]['usdc'].lower(): return amount/1e6
    q=quote(chain,CHAINS[chain]['usdc'],token,amount,block,exact_out=True)
    if q is None:  # fallback: sell-side value (upper-bound net, flagged)
        v=usd_value_in(chain,token,amount,block)
        return None if v is None else v
    return q/1e6
def decay_v3(start,curve,decay_start,block):
    if block<=decay_start: return start
    rb=curve.get('relativeBlocks',[]); ra=[int(x) for x in curve.get('relativeAmounts',[])]
    if not rb: return start
    prev_b,prev_a=0,0
    for b,a in zip(rb,ra):
        if block<=decay_start+b:
            if b==prev_b: return start-a
            frac=(block-decay_start-prev_b)/(b-prev_b)
            return int(start-(prev_a+(a-prev_a)*frac))
        prev_b,prev_a=b,a
    return start-ra[-1]
def decay_v2(start,end,t0,t1,t):
    if t<=t0: return start
    if t>=t1: return end
    return int(start+(end-start)*(t-t0)/(t1-t0))
def block_at_time(chain,ts,approx):
    # binary search around approx using timestamps
    lo,hi=max(0,approx-2000),approx+2000
    def bts(b):
        r=rpc(chain,'eth_getBlockByNumber',[hex(b),False])
        return int(r['timestamp'],16) if r else None
    for _ in range(12):
        mid=(lo+hi)//2; t=bts(mid)
        if t is None: return approx
        if t<ts: lo=mid+1
        else: hi=mid
    return lo
def gas_usd(chain,block):
    r=rpc(chain,'eth_feeHistory',[1,hex(block),[]])
    if not r: return None
    basefee=int(r['baseFeePerGas'][0],16)
    # 250k gas fill assumption, priority: Base 0.001 gwei, Eth 0.1 gwei stated
    prio=10**6 if chain==8453 else 10**8
    eth_cost=250000*(basefee+prio)/1e18
    q=quote(chain,CHAINS[chain]['weth'],CHAINS[chain]['usdc'],10**18,block//5000*5000)
    return None if not q else eth_cost*q/1e6

orders=json.loads((BASE/'orders.json').read_text())
rows=[]
for o in orders.values():
    chain=o['chainId']; cd=o.get('cosignerData') or {}
    excl=cd.get('exclusiveFiller',ZERO).lower()!=ZERO
    status=o['orderStatus']
    if chain==8453:
        dsb=cd.get('decayStartBlock')
        if dsb is None: continue
        residual = (status in ('expired','open')) or (status=='filled' and o.get('fillBlock',0)>=dsb)
        if not residual: continue
        for lag_s,lag_b in [(2,10),(5,25)]:
            blk=dsb+lag_b
            inp=decay_v3(int(o['effectiveInput']['startAmount']),o['effectiveInput'].get('curve',{}),dsb,blk)
            outs=[decay_v3(int(x['startAmount']),x.get('curve',{}),dsb,blk) for x in o['effectiveOutputs']]
            rows.append(dict(hash=o['orderHash'],chain=chain,status=status,exclusive=excl,created=o['createdAt'],lag_s=lag_s,block=blk,
                token_in=o['effectiveInput']['token'],amount_in=inp,
                token_out=o['effectiveOutputs'][0]['token'],amount_out=outs[0],n_outputs=len(outs),
                fill_block=o.get('fillBlock'),decay_start=dsb))
    else:
        dst=cd.get('decayStartTime'); det=cd.get('decayEndTime')
        if dst is None: continue
        residual=(status in ('expired','open')) or (status=='filled' and o.get('fillTimestamp',0)>=dst)
        if not residual: continue
        approx=o.get('fillBlock') or 26620811
        for lag_s in (2,5):
            t=dst+lag_s
            inp=decay_v2(int(o['effectiveInput']['startAmount']),int(o['effectiveInput']['endAmount']),dst,det,t)
            outs=[decay_v2(int(x['startAmount']),int(x['endAmount']),dst,det,t) for x in o['effectiveOutputs']]
            blk=approx+max(0,(t-1797158567)//12) if lag_s==5 else None
            rows.append(dict(hash=o['orderHash'],chain=chain,status=status,exclusive=excl,created=o['createdAt'],lag_s=lag_s,block=blk,
                token_in=o['effectiveInput']['token'],amount_in=inp,
                token_out=o['effectiveOutputs'][0]['token'],amount_out=outs[0],n_outputs=len(outs),
                fill_block=o.get('fillBlock'),decay_start=dst))
print('residual rows',len(rows),'unique orders',len(set(r['hash'] for r in rows)))
for chain in (8453,1):
    u=[r for r in rows if r['chain']==chain and r['lag_s']==5]
    print(chain,'residual eps',len(u),collections.Counter(r['status'] for r in u),'exclusive',sum(r['exclusive'] for r in u))
# price lag5 first, then lag2 for Base only (Eth lag2 block reuse lag5 block approx stated)
priced=[]
for i,r in enumerate(rows):
    if r['lag_s']==2: continue
    blk=r['block']
    if blk is None: continue
    vin=usd_value_in(r['chain'],r['token_in'],r['amount_in'],blk)
    cout=usd_cost_out(r['chain'],r['token_out'],r['amount_out'],blk) if r['n_outputs']==1 else None
    g=gas_usd(r['chain'],blk)
    net=None
    if vin is not None and cout is not None and g is not None:
        net=vin-cout-g-CHAINS[r['chain']]['buffer']
    priced.append({**r,'usd_in':vin,'usd_out_cost':cout,'gas_usd':g,'net_usd':net,'size_usd':cout})
    (BASE/'priced.json').write_text(json.dumps(priced,indent=1))
    print('row',len(priced),r['chain'],net,flush=True)
    if i%20==0: print('priced',i,'/',len(rows),flush=True)
(BASE/'priced.json').write_text(json.dumps(priced,indent=1))
for chain in (8453,1):
  for lag in (2,5):
    u=[r for r in priced if r['chain']==chain and r['lag_s']==lag]
    ex=[r for r in u if r['net_usd'] is not None]
    if not u: continue
    pos=[r['net_usd'] for r in ex if r['net_usd']>0]
    ge2=[r for r in ex if r['net_usd']>=2]
    print(f"chain {chain} lag{lag}s residual={len(u)} exact={len(ex)} net>=2 {len(ge2)} ({100*len(ge2)/max(len(ex),1):.1f}% of exact) median_pos={statistics.median(pos) if pos else None} median_net={statistics.median([r['net_usd'] for r in ex]) if ex else None} best={max([r['net_usd'] for r in ex],default=None)}")
