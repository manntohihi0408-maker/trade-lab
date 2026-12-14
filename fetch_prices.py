import yfinance as yf

tickers = ["7203.T", "6758.T", "9984.T", "8035.T", "6857.T"]
df = yf.download(tickers, period="5d", auto_adjust=False)
df.to_csv("prices_sample.csv")
print(df.tail())
