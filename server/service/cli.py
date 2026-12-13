# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linha de comando do servico.

    python -m service --install [--exe CAMINHO]
    python -m service --uninstall
    python -m service --start | --stop | --status
    python -m service --console [--enable] [--sid SID|current] [--session N]

Instalar, iniciar/parar e alterar a configuracao exigem administrador. O modo
`--console` existe para desenvolvimento e testes manuais; nao e' o modo de
producao.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from service import agent, acl, broker, config as service_config, winsvc  # noqa: E402


def _logger(verbose: bool = False) -> logging.Logger:
    logger = logging.getLogger("poltergeist.service.console")
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def _policy_from_args(args: argparse.Namespace, log: logging.Logger):
    if args.sid or args.session is not None:
        sessao = args.session if args.session is not None else acl.active_console_session()
        if sessao is None:
            raise SystemExit("sem sessao ativa; informe --session")
        sid = acl.current_sid() if args.sid == "current" else args.sid
        if not sid:
            raise SystemExit("informe --sid SID ou --sid current")
        acl.validate_sid(sid)
        return broker.BrokerPolicy(
            expected_sid=sid,
            expected_session=sessao,
            allowed_dir=broker.install_dir(),
            expected_sha256=broker.read_manifest_hash(),
        )
    return broker.resolve_policy(log=log)


def _console(args: argparse.Namespace) -> int:
    log = _logger(args.verbose)
    if args.install_dir:
        os.environ[broker.INSTALL_DIR_ENV] = str(Path(args.install_dir).resolve())
    cfg = service_config.load(args.config)
    if args.enable:
        cfg.enabled = True
        log.warning("modo privilegiado forcado SO nesta sessao de console")
    policy = _policy_from_args(args, log)
    if policy is None:
        log.error(
            "nao foi possivel descobrir a sessao/SID; rode como SYSTEM ou use "
            "--sid current --session <n>"
        )
        return 2
    log.info(
        "console: sessao=%s sid=%s pasta=%s pipe=%s",
        policy.expected_session,
        policy.expected_sid,
        policy.allowed_dir,
        broker.PIPE_NAME,
    )
    stop = threading.Event()
    b = broker.Broker(cfg, policy, log=log)
    try:
        b.serve(stop)
    except KeyboardInterrupt:
        log.info("interrompido")
    finally:
        stop.set()
    return 0


def _config_command(args: argparse.Namespace) -> int:
    cfg = service_config.load(args.config)
    if args.set_enabled:
        cfg.enabled = args.set_enabled == "on"
        if not cfg.enabled:
            cfg.uac = False
            cfg.elevated = False
    if args.set_elevated:
        if args.set_elevated == "on" and not cfg.enabled:
            print("ligue o modo privilegiado primeiro (--set-enabled on)")
            return 2
        cfg.elevated = args.set_elevated == "on"
        if not cfg.elevated:
            cfg.uac = False
    if args.set_uac:
        if args.set_uac == "on":
            if not cfg.enabled:
                print("ligue o modo privilegiado primeiro (--set-enabled on)")
                return 2
            if not cfg.elevated:
                print("ligue a entrada em janelas elevadas primeiro (--set-elevated on)")
                return 2
            cfg.uac = True
            print(
                "AVISO: com o UAC ligado, o aparelho pareado podera aprovar "
                "qualquer pedido de administrador e elevar programas neste PC."
            )
        else:
            cfg.uac = False
    if args.set_idle is not None:
        try:
            minutos = 0 if args.set_idle == "off" else int(args.set_idle)
        except ValueError:
            print("--set-idle aceita 'off' ou minutos (0-1440)")
            return 2
        if not 0 <= minutos <= service_config.IDLE_MAX_MINUTES:
            print(f"--set-idle aceita 0-{service_config.IDLE_MAX_MINUTES} minutos")
            return 2
        cfg.idle_minutes = minutos
        if minutos:
            print(
                f"AVISO: o modo privilegiado vai desligar sozinho depois de "
                f"{minutos} min sem uso (precisa ligar de novo no PC)."
            )
        else:
            print("desligamento automatico por ociosidade desativado.")
    service_config.ensure_secure_dir()
    caminho = service_config.save(cfg, args.config)
    print(
        f"configuracao gravada em {caminho}: "
        f"enabled={cfg.enabled} elevated={cfg.elevated} uac={cfg.uac} "
        f"idle_minutes={cfg.idle_minutes}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="PoltergeistService",
        description="Broker local do Poltergeist (UAC e janelas elevadas).",
    )
    parser.add_argument("--config", help="caminho alternativo do service.json")
    parser.add_argument("--verbose", action="store_true", help="log detalhado")
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--install", action="store_true", help="instala o servico")
    grupo.add_argument("--uninstall", action="store_true", help="remove o servico")
    grupo.add_argument("--start", action="store_true", help="inicia o servico")
    grupo.add_argument("--stop", action="store_true", help="para o servico")
    grupo.add_argument("--status", action="store_true", help="estado do servico")
    grupo.add_argument("--console", action="store_true", help="roda o broker no console")
    grupo.add_argument("--agent", action="store_true", help=argparse.SUPPRESS)
    grupo.add_argument("--service", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--exe", help="executavel a registrar (padrao: o atual)")
    parser.add_argument("--enable", action="store_true", help="console: forca modo ligado")
    parser.add_argument("--sid", help="console: SID do cliente (ou 'current')")
    parser.add_argument("--session", type=int, help="console: sessao esperada")
    parser.add_argument(
        "--install-dir",
        help="pasta de instalacao (padrao: ProgramFiles\\Poltergeist)",
    )
    parser.add_argument(
        "--set-enabled",
        choices=("on", "off"),
        help="grava o interruptor do modo privilegiado (requer admin)",
    )
    parser.add_argument(
        "--set-elevated",
        choices=("on", "off"),
        help="liga/desliga a entrada em janelas elevadas (requer admin)",
    )
    parser.add_argument(
        "--set-uac",
        choices=("on", "off"),
        help="liga/desliga a aprovacao remota de UAC (requer enabled+elevated)",
    )
    parser.add_argument(
        "--set-idle",
        metavar="MIN",
        help="desliga o modo privilegiado depois de MIN minutos sem uso "
        "(0 ou 'off' desativa)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.install:
            exe = args.exe or (sys.executable if getattr(sys, "frozen", False) else None)
            if not exe:
                raise SystemExit(
                    "use --exe CAMINHO (fora do .exe, o Python nao e' o servico)"
                )
            destino = winsvc.install(exe, install_dir=args.install_dir)
            print(f"servico {winsvc.SERVICE_NAME} instalado: {destino}")
            return 0
        if args.uninstall:
            winsvc.uninstall()
            print(f"servico {winsvc.SERVICE_NAME} removido")
            return 0
        if args.start:
            winsvc.start()
            print(f"servico {winsvc.SERVICE_NAME} iniciado")
            return 0
        if args.stop:
            winsvc.stop()
            print(f"servico {winsvc.SERVICE_NAME} parado")
            return 0
        if args.status:
            print(winsvc.service_status())
            return 0
        if args.console:
            return _console(args)
        if args.agent:
            return agent.serve(threading.Event())
        if args.service:
            return winsvc.run_service()
        if args.set_enabled or args.set_elevated or args.set_uac or args.set_idle is not None:
            return _config_command(args)
        build_parser().print_help()
        return 0
    except OSError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - mensagem amigavel
        print(f"erro inesperado: {exc}", file=sys.stderr)
        return 1
