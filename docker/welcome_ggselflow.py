import asyncio
import os
import platform

from ggselflow import Bot, F
from ggselflow.models import MessageHandlerResult

print("ggselflow — асинхронный фреймворк ботов для GGSel")
print("Автор: Shprotoli")
print("GitHub: https://github.com/Shprotoli/GGSelFlow")
print("ggsel_py: https://github.com/Shprotoli/py-GgselApi")
print(f"Python {platform.python_version()}")

bot = Bot(api_key=os.environ["GGSEL_API_KEY"], token=os.environ["GGSEL_TOKEN"])


@bot.subscribe.message(F.message == "/ping")
async def on_ping(result: MessageHandlerResult):
    await result.answer("pong")
    print(f"Чат {result.chat_id}: /ping -> pong")


@bot.every(minutes=1, run_at_start=True)
async def show_balance():
    balance = await bot.ggsel.account.balance(cached=False)
    print(f"GGSel API доступен, баланс: {balance.amount_t_free}")


asyncio.run(bot.run())
