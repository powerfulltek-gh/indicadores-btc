# Indicadores de BTC

Cada hora calcula con velas públicas de Binance varios indicadores de BTC y una cartera Donchian diaria simulada, y los guarda en `estado.json`. Los dos bloques son independientes: si uno falla, el otro sigue disponible. No opera, no usa claves y no es una recomendación de inversión.

El oscilador ROC-Weighted MA sigue el [script público de SeerQuant](https://www.tradingview.com/script/MzqmLWB1-ROC-Weighted-MA-Oscillator-SeerQuant/) (Mozilla Public License 2.0). `calcular.py` se publica bajo esa misma licencia: https://mozilla.org/MPL/2.0/
