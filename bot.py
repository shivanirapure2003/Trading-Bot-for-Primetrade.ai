import argparse
import logging
import sys
import time
from binance.client import Client
from binance.exceptions import BinanceAPIException

# ---------------- LOGGING ----------------
logging.basicConfig(
    filename="bot.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger()


# ---------------- BOT CLASS ----------------
class BasicBot:
    def __init__(self, api_key, api_secret, testnet=True):
        self.client = Client(api_key, api_secret, testnet=testnet)
        self.symbol_info = {}
        self._sync_time()

        # Patch request with retry
        self.client._request = self._patch_request(self.client._request)
    
    def _sync_time(self):
        """Synchronize local offset with Binance server time"""
        server_time = self.client.futures_time()['serverTime']
        local_time = int(time.time() * 1000)
        self.client.TIME_OFFSET = server_time - local_time
        logger.info(f"Time offset set to {self.client.TIME_OFFSET} ms")

    def _patch_request(self, func):
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except BinanceAPIException as e:
                if e.code == -1021:  # Timestamp error
                    logger.warning("Timestamp out of sync, resyncing...")
                    self._sync_time()
                    return func(*args, **kwargs)  # retry once
                raise
        return wrapper
        

    def _get_symbol_info(self, symbol):
        """Fetch exchange info to validate filters"""
        if symbol not in self.symbol_info:
            info = self.client.futures_exchange_info()
            for s in info["symbols"]:
                if s["symbol"] == symbol:
                    self.symbol_info[symbol] = s
        return self.symbol_info[symbol]

    def _validate_order(self, symbol, qty, price=None):
        """Validate against Binance filters (minNotional, stepSize, tickSize)"""
        info = self._get_symbol_info(symbol)
        filters = {f["filterType"]: f for f in info["filters"]}

        # Min Notional
        min_notional = float(filters["MIN_NOTIONAL"]["notional"])
        notional = (price or 1) * qty
        if notional < min_notional:
            raise ValueError(
                f"Order notional {notional} < minNotional {min_notional} for {symbol}"
            )

        # Step size (quantity increment)
        step_size = float(filters["LOT_SIZE"]["stepSize"])
        qty = round((qty // step_size) * step_size, 8)

        # Tick size (price increment)
        if price:
            tick_size = float(filters["PRICE_FILTER"]["tickSize"])
            price = round((price // tick_size) * tick_size, 2)

        return qty, price

    def place_order(self, symbol, side, order_type, qty, price=None, max_retries=3):
        """Place order with retries and error handling"""
        try:
            qty, price = self._validate_order(symbol, qty, price)
        except ValueError as e:
            logger.error(e)
            print(f"Validation Error: {e}")
            return None

        payload = {
            "symbol": symbol,
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": qty,
        }

        if order_type.upper() == "LIMIT":
            payload["price"] = price
            payload["timeInForce"] = "GTC"

        attempt = 0
        while attempt < max_retries:
            try:
                logger.info(f"Placing order: {payload}")
                order = self.client.futures_create_order(**payload)
                logger.info(f"Order success: {order}")
                print("✅ Order placed:", order)
                return order
            except BinanceAPIException as e:
                logger.error(f"Binance API error: {e}")
                print(f"❌ Binance API error: {e}")
                if e.code == -1000:  # Retry only for server errors
                    attempt += 1
                    time.sleep(1 * attempt)
                    continue
                break
            except Exception as e:
                logger.error(f"Unexpected error: {e}")
                print(f"❌ Unexpected error: {e}")
                break
        return None


# ---------------- CLI ----------------
def main():
    parser = argparse.ArgumentParser(description="Basic Binance Futures Trading Bot")
    parser.add_argument("--api-key", required=True, help="API Key")
    parser.add_argument("--api-secret", required=True, help="API Secret")

    subparsers = parser.add_subparsers(dest="command")

    # Order command
    order_parser = subparsers.add_parser("order")
    order_parser.add_argument("--symbol", required=True, help="Trading pair e.g. BTCUSDT")
    order_parser.add_argument("--side", required=True, choices=["BUY", "SELL"])
    order_parser.add_argument("--type", required=True, choices=["MARKET", "LIMIT"])
    order_parser.add_argument("--qty", type=float, required=True)
    order_parser.add_argument("--price", type=float, help="Price (for LIMIT orders)")

    args = parser.parse_args()

    bot = BasicBot(args.api_key, args.api_secret, testnet=True)

    if args.command == "order":
        bot.place_order(
            args.symbol, args.side, args.type, args.qty, price=args.price
        )
    else:
        print("No valid command provided. Use 'order'.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
