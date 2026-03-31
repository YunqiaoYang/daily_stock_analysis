#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试脚本：连接富途 OpenD，打印持仓与订单摘要

用法示例：
  python scripts/test_futu_api.py            # 使用 .env 或环境变量配置
  python scripts/test_futu_api.py --host 127.0.0.1 --port 11111 --market HK

要求：已安装 futu-api（pip install futu-api），并启动 OpenD
"""

import argparse
import logging
import sys

sys.path.append(".")  # 确保可以导入 data_provider 模块

def build_parser():
    p = argparse.ArgumentParser(description="测试富途 OpenD 连接与持仓查询")
    p.add_argument("--host", type=str, default=None, help="OpenD 主机，优先级高于环境变量")
    p.add_argument("--port", type=int, default=None, help="OpenD 端口，优先级高于环境变量")
    p.add_argument("--market", type=str, choices=["CN", "HK", "US", "SG"], default="US", help="市场类型")
    p.add_argument("--pwd", type=str, default="134524", help="交易密码（优先于环境变量 FUTU_TRADE_PWD）")
    p.add_argument("--list-orders", action="store_true", help="同时列出近订单")
    return p


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
    args = build_parser().parse_args()

    try:
        from data_provider.futu_fetcher import get_futu_fetcher, FUTU_AVAILABLE
    except Exception as e:
        print("无法导入富途模块：", e)
        sys.exit(2)

    if not FUTU_AVAILABLE:
        print("futu-api 未安装或不可用，请运行: pip install futu-api")
        sys.exit(2)

    fetcher = get_futu_fetcher(
        host=args.host,
        port=args.port,
        trade_password=args.pwd,
        market=args.market
    )

    if fetcher is None:
        print("无法创建 FutuDataFetcher（请检查环境变量或模块依赖）")
        sys.exit(2)

    print(f"连接 OpenD: {fetcher.host}:{fetcher.port} (market={fetcher.market})")
    ok = fetcher.connect()
    if not ok:
        print("连接 OpenD 失败，请确认富途客户端 OpenD 已启动")
        sys.exit(1)

    # 获取持仓并打印格式化结果
    positions = fetcher.get_positions()
    if not positions:
        print("未获取到持仓或持仓为空（可能未解锁/无持仓）")
    else:
        print("---- 持仓列表 ----")
        for p in positions:
            print(f"{p.code} | {p.stock_name} | qty={p.qty} | cost={p.cost_price} | cur={p.current_price} | pl%={p.pl_ratio}")

        print('\n---- 持仓（AI 格式化） ----')
        try:
            print(fetcher.format_positions_for_analysis())
        except Exception as e:
            print("格式化持仓时出错：", e)

    # 可选：列出最近订单
    if args.list_orders:
        orders = fetcher.get_orders()
        print(f"---- 订单（共 {len(orders)} 条） ----")
        for o in orders[:20]:
            print(f"{o.order_id} | {o.code} | {o.trd_side} | qty={o.qty} | price={o.price} | status={o.order_status}")

    # 获取账户信息
    try:
        acc = fetcher.get_account_info()
        if acc:
            print('\n---- 账户信息 ----')
            for k, v in acc.items():
                print(f"{k}: {v}")
    except Exception:
        pass

    fetcher.close()
    print("测试完成")


if __name__ == '__main__':
    main()
