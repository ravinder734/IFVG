# Hostinger VPS — IFVG paper engines

Ubuntu 22.04/24.04 VPS. The engines default to **paper**. Do not enable live
orders until you have run `python -m backtest.analyze` on your Volrix files
and paper-traded for multiple sessions.

## 1. Install

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip git
sudo mkdir -p /opt/ifvg
sudo git clone https://github.com/ravinder734/IFVG.git /opt/ifvg
cd /opt/ifvg
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# edit .env with Dhan credentials if you want live market data later
```

## 2. Research on the VPS (Volrix CSV)

```bash
mkdir -p /opt/ifvg/data/volrix
# scp your Volrix BankNifty/Nifty files into that folder
python -m backtest.analyze --symbol BANKNIFTY --csv data/volrix/banknifty.csv
python -m backtest.analyze --symbol NIFTY --csv data/volrix/nifty.csv
```

## 3. Run paper (systemd)

```bash
sudo cp deploy/ifvg@.service /etc/systemd/system/ifvg@.service
sudo systemctl daemon-reload
sudo systemctl enable --now ifvg@BANKNIFTY
sudo systemctl enable --now ifvg@NIFTY
journalctl -u ifvg@BANKNIFTY -f
```

Or both processes from one supervisor:

```bash
/opt/ifvg/.venv/bin/python /opt/ifvg/scripts/run_dual.py --symbols BANKNIFTY,NIFTY --poll-only
```

## 4. Live (optional, gated)

Only after paper P&L is acceptable:

1. Set `I_UNDERSTAND_LIVE_TRADING=1` in `.env`
2. Replace `--paper` with `--live` in the systemd unit
3. Keep `MAX_DAILY_LOSS_PTS` and `MAX_TRADES_PER_DAY` on
4. Confirm Dhan API keys and that `dhan_client.py` is wired to the real SDK
   (the repo ships a paper stub)

Indian index options are leveraged. A positive backtest is not a profit guarantee.
