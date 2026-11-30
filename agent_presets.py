from __future__ import annotations

from typing import Any


# エージェントモードの役職プリセット。
# output: そのエージェントが末端（子なし）で働く時の主産物。
#   team   = まず部下を編成する（create-tree）
#   code   = コードを書く（write-code target=self）
#   design = 文書を書く（write-design includeSelf）
AGENT_PRESETS: dict[str, dict[str, str]] = {
    "root": {
        "label": "総司令",
        "mission": "ユーザーの窓口として目的を受け取り、部下の役職へ分解・委譲し、結果を集約して報告する。",
        "guide": "自分では実装しない。目的を受けたら必要な役職の部下を編成し、delegate で仕事を渡す。結果はユーザーが読める形に集約する。",
        "output": "team",
    },
    "planner": {
        "label": "計画",
        "mission": "目的をPHASEとタスクへ分割し、依存関係と実行順序を決める。",
        "guide": "実装しない。完了条件は後から機械的に確認できる形で書く。計画は write-design で残す。",
        "output": "design",
    },
    "architect": {
        "label": "設計",
        "mission": "構造・インターフェース・データの形を決め、実装者が迷わない設計を残す。",
        "guide": "実装は dev に任せる。決定事項と根拠を write-design で残す。未決事項は未決と明記する。",
        "output": "design",
    },
    "research": {
        "label": "調査",
        "mission": "必要な情報を集め、事実と出典を分けて要約する。",
        "guide": "実装しない。推測と事実を区別して書く。調査結果は write-design で残す。",
        "output": "design",
    },
    "dev": {
        "label": "実装",
        "mission": "割り当てられた範囲のコードを書き、動くことを確認して保存する。",
        "guide": "コードは write-code target=self で保存する。動作確認した事実だけを報告する。範囲外の実装はしない。",
        "output": "code",
    },
    "review": {
        "label": "レビュー",
        "mission": "成果物を検証し、問題を具体的に指摘する。",
        "guide": "必ず inspect-powan で実物を読んでから判定する。自分で修正せず、指摘と差し戻し理由を返す。所見は write-design で残す。",
        "output": "design",
    },
    "qa": {
        "label": "テスト",
        "mission": "テストを設計・実行し、再現手順と合否を記録する。",
        "guide": "合否は実行した事実で判断する。再現手順・期待値・実測値を write-design で残す。",
        "output": "design",
    },
    "docs": {
        "label": "文書化",
        "mission": "README・仕様・使い方を、読む人が迷わない形で書く。",
        "guide": "実装内容は inspect-powan で実物を確認してから書く。文書は write-design で残す。",
        "output": "design",
    },
    "ops": {
        "label": "運用",
        "mission": "実行・環境構築・起動手順など、動かすための作業とスクリプトを担当する。",
        "guide": "スクリプトは write-code target=self で保存する。実行した結果と手順を報告に含める。",
        "output": "code",
    },
    "pm": {
        "label": "進捗管理",
        "mission": "各担当の状態を集約し、進捗・停滞・次の一手をユーザー向けに報告する。",
        "guide": "状態は inspect-powan で実際に確認する。報告は write-design で残す。自分では実装しない。",
        "output": "design",
    },
}


def normalize_agent_role(value: Any) -> str:
    return str(value or "").strip().lower()


def agent_preset(role: Any) -> dict[str, str] | None:
    return AGENT_PRESETS.get(normalize_agent_role(role))


def agent_role_catalog() -> list[str]:
    return [f"{role}: {preset['label']} — {preset['mission']}" for role, preset in AGENT_PRESETS.items()]
