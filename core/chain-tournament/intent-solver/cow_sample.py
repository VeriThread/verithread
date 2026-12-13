import urllib.request,json,time,collections,statistics,pathlib
out=pathlib.Path.home()/"workspace/verithread-core/chain-tournament/intent-solver/cow_sample.json"
res={}
for net,step in [('base',200),('mainnet',50)]:
    latest=json.load(urllib.request.urlopen(f'https://api.cow.fi/{net}/api/v2/solver_competition/latest',timeout=20))
    aid=latest['auctionId']; rows=[]
    # sample backwards; stop when start block >24h old approx: base 432k blocks, mainnet 7200
    maxblocks=432000 if net=='base' else 7200
    startblock=latest['auctionStartBlock']
    for i in range(120):
        try:
            d=json.load(urllib.request.urlopen(f'https://api.cow.fi/{net}/api/v2/solver_competition/{aid-i*step}',timeout=20))
        except Exception as e:
            print(net,i,e); continue
        if startblock-d['auctionStartBlock']>maxblocks: break
        wins=[s for s in d['solutions'] if s.get('isWinner')]
        rows.append({'auctionId':d['auctionId'],'block':d['auctionStartBlock'],'orders_in_auction':len(d['auction']['orders']),
          'solutions':len(d['solutions']),'winner':wins[0]['solverAddress'] if wins else None,
          'winner_orders':len(wins[0]['orders']) if wins else 0,
          'winner_score':int(wins[0]['score']) if wins else 0,
          'txs':len(d.get('transactionHashes') or [])})
        time.sleep(0.15)
    res[net]=rows
    print(net,'sampled',len(rows),'block span',rows[0]['block']-rows[-1]['block'] if rows else 0)
    c=collections.Counter(r['winner'] for r in rows if r['winner'])
    print(' winners',c.most_common(5),'top share',c.most_common(1)[0][1]/max(1,sum(c.values())))
    print(' median solutions',statistics.median([r['solutions'] for r in rows]),'median winner_orders',statistics.median([r['winner_orders'] for r in rows]))
out.write_text(json.dumps(res,indent=1))
