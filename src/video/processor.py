from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv

from src.config.settings import CaptureConfig
from src.utils.logger import logger
from src.video.buffer import SegmentBuffer

load_dotenv()

CAMERA_STALE_AFTER_SEC = 10.0


def build_highlight(cfg: CaptureConfig, segbuf: SegmentBuffer, *, runner=None) -> Optional[Path]:
    logger.info("Botão apertado! Aguardando pós-buffer...")

    # Pasta para arquivos com erro de build
    fail_build_dir = cfg.failed_dir_highlight / "build_failed"
    fail_build_dir.mkdir(parents=True, exist_ok=True)

    click_ts = time.time()
    if cfg.post_segments is not None:
        wait_after = cfg.post_segments * cfg.seg_time
    else:
        wait_after = cfg.post_seconds
    time.sleep(max(0, wait_after) + 0.50)

    diagnostics = segbuf.diagnostics(stale_after_sec=CAMERA_STALE_AFTER_SEC)
    if not diagnostics.buffer_fresh:
        logger.warning(
            "[%s] Buffer não está fresco após trigger: status=%s age=%s count=%s",
            cfg.camera_id,
            diagnostics.buffer_status,
            diagnostics.segment_age_sec,
            diagnostics.segment_count,
        )
        return None

    # Calcula quantos segmentos de vídeo são necessários para cobrir o tempo total do highlight
    # (pré-buffer + pós-buffer). Como cada segmento tem duração cfg.seg_time, dividimos o tempo
    # total pela duração do segmento e arredondamos para garantir cobertura completa.
    pre_seg = (
        cfg.pre_segments
        if cfg.pre_segments is not None
        else max(1, int(round(cfg.pre_seconds / cfg.seg_time)))
    )
    post_seg = (
        cfg.post_segments
        if cfg.post_segments is not None
        else max(1, int(round(cfg.post_seconds / cfg.seg_time)))
    )
    need = max(1, pre_seg + post_seg)
    logger.info(f"{need} segmentos são necessários para o highlight")

    def _segnum_from_path(s):
        try:
            return int(Path(s).stem.replace("buffer", ""))
        except:
            return -1

    # Ultimos videos em buffer
    selected_videos = sorted(segbuf.snapshot_last(need), key=_segnum_from_path)
    logger.info(f"Total de segmentos selecionados: {len(selected_videos)}")

    if not selected_videos:
        logger.warning("Nenhum segmento capturado — encerrando")
        return None

    # Cria uma pasta de staging apenas para o arquivo de manifesto (concat list)
    timestamp = datetime.fromtimestamp(click_ts, tz=timezone.utc).strftime(
        "%Y%m%d-%H%M%S-%fZ"
    )

    # Usamos a pasta de clipes gravados para o arquivo de lista temporário
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    concat_list_path = cfg.clips_dir / f"concat_{timestamp}.txt"

    valid_segments = [
        p
        for p in (Path(s) for s in selected_videos)
        if p.exists() and p.stat().st_size > 0
    ]
    if not valid_segments or len(valid_segments) < 2:
        logger.warning("Nenhum segmento válido encontrado — encerrando")
        return None

    with open(concat_list_path, "w") as f:
        for seg_path in valid_segments:
            f.write(f"file '{seg_path.resolve()}'\n")

    out_mp4 = cfg.clips_dir / f"highlight_{cfg.camera_id}_{timestamp}.mp4"
    out_tmp_mp4 = cfg.clips_dir / f"highlight_{cfg.camera_id}_{timestamp}.tmp.mp4"

    try:
        # Concat segmentos TS → MP4 direto com -c copy (sem re-encode).
        # Os segmentos já foram re-encoded na captura com error concealment,
        # então o stream H.264 está limpo. A concatenação só precisa:
        # - genpts: regenerar PTS caso algum segmento tenha descontinuidade
        # - ignore_err: tolerar eventuais resíduos de corrupção sem abortar
        # - avoid_negative_ts: normalizar base temporal para MP4
        # - faststart: moov atom no início para streaming progressivo
        command = [
                "ffmpeg",
                "-nostdin",
                "-fflags",
                "+genpts",
                "-err_detect",
                "ignore_err",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list_path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                "-avoid_negative_ts",
                "make_zero",
                str(out_tmp_mp4),
            ]
        if runner is None:
            subprocess.run(command, check=True)
        else:
            runner(command)

        out_tmp_mp4.replace(out_mp4)

        logger.info(f"Highlight salvo: {out_mp4}")
        return out_mp4

    except Exception as e:
        logger.exception(f"Falha ao construir highlight: {e}")

        # Move quaisquer saídas parciais para a pasta de falha
        try:
            if out_mp4.exists():
                out_mp4.replace(fail_build_dir / out_mp4.name)
        except Exception:
            pass
        try:
            if out_tmp_mp4.exists():
                out_tmp_mp4.replace(fail_build_dir / out_tmp_mp4.name)
        except Exception:
            pass

        err_txt = fail_build_dir / f"{timestamp}.error.txt"
        err_txt.write_text(f"build_highlight failed: {e}\n", encoding="utf-8")
        return None

    finally:
        try:
            concat_list_path.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            if "out_tmp_mp4" in locals() and out_tmp_mp4.exists():
                out_tmp_mp4.unlink(missing_ok=True)
        except Exception:
            pass



def ffprobe_metadata(path: Path) -> Dict[str, Any]:
    """
    Usa ffprobe para extrair metadados básicos.
    Requer ffprobe no PATH.
    """
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,width,height,r_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    info = json.loads(r.stdout)
    stream = info.get("streams", [{}])[0]
    fmt = info.get("format", {})
    fps_str = stream.get("r_frame_rate", "0/1")
    try:
        num, den = fps_str.split("/")
        fps = float(num) / float(den) if float(den) != 0 else 0.0
    except Exception:
        fps = 0.0
    return {
        "codec": stream.get("codec_name"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "fps": fps,
        "duration_sec": float(fmt.get("duration", 0.0)),
    }


def enqueue_clip(cfg: CaptureConfig, clip_path: Path) -> Path:
    """
    Move o arquivo para a fila (queue_dir) e salva metadados .json ao lado.
    """
    logger.info("Enfileirando clipe...")
    clip_path = clip_path.resolve()
    size_bytes = clip_path.stat().st_size
    # Em modo leve, evitamos hash caro neste momento
    light_mode = (os.getenv("GN_LIGHT_MODE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "y",
        "on",
    }

    sha256 = None if light_mode else _sha256_file(clip_path)
    meta = ffprobe_metadata(clip_path)
    payload = {
        "type": "highlight_raw",
        "capture_client_id": os.getenv("GN_CLIENT_ID") or os.getenv("CLIENT_ID"),
        "camera_id": cfg.camera_id,
        "camera_metadata_enabled": True,
        "camera_assignment_enabled": bool(getattr(cfg, "venue_id", None)),
        "capture_venue_id": getattr(cfg, "venue_id", None) or os.getenv("GN_VENUE_ID") or os.getenv("VENUE_ID"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "file_name": clip_path.name,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "meta": meta,
        "pre_seconds": cfg.pre_seconds,
        "post_seconds": cfg.post_seconds,
        "seg_time": cfg.seg_time,
        "pre_segments": cfg.pre_segments,
        "post_segments": cfg.post_segments,
        "status": "queued",
    }

    dst = cfg.queue_dir / clip_path.name
    meta_path = cfg.queue_dir / (clip_path.stem + ".json")

    # move para a fila e grava sidecar
    shutil.move(str(clip_path), str(dst))
    meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    logger.info(f"Enfileirado para tratamento: {dst}")
    return dst


def add_image_watermark(
    input_path: str,
    watermark_path: str,
    output_path: str,
    secondary_watermark_path: Optional[str] = None,
    margin: int = 5,
    opacity: float = 0.8,
    rel_width: float = 0.18,
    secondary_rel_width: Optional[float] = None,
    codec: str = "libx264",
    crf: int = 18,
    preset: str = "medium",
    vertical_format: bool = False,
    top_watermark_path: Optional[str] = None,
    runner=None,
    threads: int | None = None,
    watermark_layout: dict | None = None,
) -> None:
    """
    Aplica marca d'água de imagem usando ffmpeg.

    - A largura base é `rel_width * largura_do_vídeo`; as logos do cliente
      usam fatores 0.70 (superior) e 1.05 (inferior), mantendo a proporção.
    - Aplica opacidade (canal alpha) e sobrepõe com margens.
    - Se `vertical_format=True`: recorta o centro do vídeo para 9:16 (crop apenas,
      sem scale forçado). A resolução final é a do crop — sem upscale artificial.
    - Em `vertical_format`, a marca d'água é posicionada no topo central dentro da safe zone.
    - A logo secundária fica no canto inferior esquerdo e a logo superior opcional
      no canto superior esquerdo, em ambos os formatos, com `margin` da quina.
      Imagens do cliente ausentes são omitidas com aviso; a principal é obrigatória.
    - No horizontal, a logo principal permanece centralizada no rodapé.
    - Requer ffmpeg no PATH.
    """
    logger.info(
        f"Adicionando marca d'água ao vídeo (vertical_format={vertical_format}, "
        f"crf={crf}, preset={preset})..."
    )
    in_p = Path(input_path)
    wm_p = Path(watermark_path)
    secondary_wm_p = Path(secondary_watermark_path) if secondary_watermark_path else None
    top_wm_p = Path(top_watermark_path) if top_watermark_path else None
    if not in_p.exists():
        raise FileNotFoundError(f"Vídeo inexistente: {input_path}")
    if not wm_p.exists():
        raise FileNotFoundError(f"Watermark inexistente: {watermark_path}")
    if secondary_wm_p is not None and not secondary_wm_p.exists():
        logger.warning(
            "Watermark secundária inexistente: %s; continuando sem esta logo.",
            secondary_watermark_path,
        )
        secondary_wm_p = None
    if top_wm_p is not None and not top_wm_p.exists():
        logger.warning(
            "Watermark superior inexistente: %s; continuando sem esta logo.",
            top_watermark_path,
        )
        top_wm_p = None

    meta = ffprobe_metadata(in_p)
    vw = int(meta.get("width") or 0)
    vh = int(meta.get("height") or 0)
    if vw <= 0:
        raise RuntimeError("Não foi possível obter largura do vídeo via ffprobe.")

    if vertical_format:
        # Crop central 9:16: mantém altura original, corta laterais.
        # Para 1920x1080: vw_final = int(1080 * 9/16) = 607, vh_final = 1080.
        # Sem scale forçado — a resolução pós-crop é a resolução final.
        transform_filter = "[0:v]crop=ih*9/16:ih:(iw-ih*9/16)/2:0[v_transformed]"
        input_video_label = "[v_transformed]"
        vw_final = max(1, int(vh * 9 / 16))
        vh_final = vh
        if watermark_layout is not None:
            vw_final = max(2, int(min(vw, vh * 9 / 16)) // 2 * 2)
            vh_final = vh // 2 * 2
            transform_filter = f'[0:v]crop={vw_final}:{vh_final}:(iw-{vw_final})/2:0[v_transformed]'
        logger.info(f"Vertical format: crop 9:16 — {vw}x{vh} → {vw_final}x{vh_final}")
    else:
        transform_filter = None
        input_video_label = "[0:v]"
        vw_final = vw
        vh_final = vh

    # Largura alvo da(s) marca(s) d'água baseada na largura final do vídeo.
    # Sem cap artificial — respeita o valor configurado.
    primary_rel_width = float(rel_width)
    secondary_base_rel = rel_width if secondary_rel_width is None else secondary_rel_width
    secondary_rel = float(secondary_base_rel)
    alpha = float(opacity)
    wm_w = max(1, int(vw_final * primary_rel_width))
    wm2_w = max(1, int(vw_final * secondary_rel * 1.05))
    wm_top_w = max(1, int(vw_final * secondary_rel * 0.70))
    overlay_y = (
        str(max(int(margin), int(vh_final * 0.08)))
        if vertical_format
        else f"main_h-overlay_h-{int(margin)}"
    )

    # Filtro base: watermark principal no topo central (vertical) ou rodapé (horizontal)
    filt_parts = []
    if transform_filter:
        filt_parts.append(transform_filter)
    filt_parts.append(
        f"[1:v]scale={wm_w}:-1,format=rgba,colorchannelmixer=aa={alpha:.3f}[wm1]"
    )

    # Principal centralizada; logos do cliente nas duas quinas esquerdas.
    final_video_label = "[v]"
    primary_output = "[v1]" if secondary_wm_p is not None or top_wm_p is not None else "[v]"
    filt_parts.append(
        f"{input_video_label}[wm1]overlay="
        f"x=(main_w-overlay_w)/2:y={overlay_y}{primary_output}"
    )
    if secondary_wm_p is not None:
        filt_parts.append(
            f"[2:v]scale={wm2_w}:-1,format=rgba,colorchannelmixer=aa={alpha:.3f}[wm2]"
        )
        secondary_output = "[v2]" if top_wm_p is not None else "[v]"
        filt_parts.append(
            f"[v1][wm2]overlay=x={int(margin)}:"
            f"y=main_h-overlay_h-{int(margin)}{secondary_output}"
        )
    if top_wm_p is not None:
        top_index = 3 if secondary_wm_p is not None else 2
        top_input = "[v2]" if secondary_wm_p is not None else "[v1]"
        filt_parts.append(
            f"[{top_index}:v]scale={wm_top_w}:-1,format=rgba,colorchannelmixer=aa={alpha:.3f}[wm_top]"
        )
        filt_parts.append(
            f"{top_input}[wm_top]overlay=x={int(margin)}:y={int(margin)}[v]"
        )

    if watermark_layout is not None:
        from src.config.watermark_layout import background_filter, image_rect
        placements = watermark_layout['placements']
        filt_parts = [transform_filter] if transform_filter else []
        slots = [('institutional', 1)]
        if secondary_wm_p is not None: slots.append(('clientBottom', 2))
        if top_wm_p is not None: slots.append(('clientTop', 3 if secondary_wm_p is not None else 2))
        previous = input_video_label
        for number, (slot, index) in enumerate(slots):
            p = placements[slot]
            x, y, width, height = image_rect(p, p['imageWidth'], p['imageHeight'], vw_final, vh_final)
            plate_filter = background_filter(p, vw_final, vh_final)
            if plate_filter:
                background = f'[layout_bg_{number}]'
                filt_parts.append(f'{previous}{plate_filter}{background}')
                previous = background
            scaled = f'[layout_{number}]'
            output = '[v]' if number == len(slots)-1 else f'[layout_out_{number}]'
            filt_parts.append(f'[{index}:v]scale={width}:{height},format=rgba,colorchannelmixer=aa={p["opacity"]:.6f}{scaled}')
            filt_parts.append(f'{previous}{scaled}overlay=x={x}:y={y}{output}')
            previous = output

    filt = ";".join(filt_parts)

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(in_p),
        "-i",
        str(wm_p),
    ]
    if secondary_wm_p is not None:
        cmd.extend(["-i", str(secondary_wm_p)])
    if top_wm_p is not None:
        cmd.extend(["-i", str(top_wm_p)])
    cmd.extend(
        [
        "-filter_complex",
        filt,
        "-map",
        final_video_label,
        "-map",
        "0:a?",
        "-c:v",
        codec,
        "-preset",
        preset,
        "-crf",
        str(int(crf)),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-movflags",
        "+faststart",
        str(output_path),
        ]
    )
    if threads is not None:
        cmd[1:1] = ["-threads", str(threads), "-filter_threads", str(threads), "-filter_complex_threads", str(threads)]
        cmd[-1:-1] = ["-threads", str(threads)]
    try:
        if runner is None:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
        else:
            runner(cmd)
    except subprocess.CalledProcessError as e:
        logger.error(
            f"Erro crítico no FFmpeg (Watermark):\nComando: {' '.join(cmd)}\nDetalhes:\n{e.stderr}"
        )
        raise RuntimeError(
            f"FFmpeg falhou ao aplicar marca d'água: {e.stderr[-200:]}"
        ) from e


def _sha256_file(p: Path, chunk: int = 1024 * 1024) -> str:
    """Calcula hash SHA-256 de um arquivo."""
    h = hashlib.sha256()
    with p.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def generate_thumbnail(
    input_path: Path, output_path: Path, at_sec: float | None = None
) -> None:
    """Gera thumbnail .jpg no meio do vídeo (ou em at_sec) usando ffmpeg."""
    input_path = Path(input_path)
    output_path = Path(output_path)
    if not input_path.exists():
        raise FileNotFoundError(f"Vídeo inexistente: {input_path}")

    meta = ffprobe_metadata(input_path)
    dur = float(meta.get("duration_sec") or 0.0)
    t = at_sec if at_sec is not None else (dur * 0.5 if dur > 0 else 0.0)

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-threads",
        "1",
        "-ss",
        f"{t:.3f}",
        "-i",
        str(input_path),
        "-frames:v",
        "1",
        "-threads",
        "1",
        "-update",
        "1",
        "-q:v",
        "2",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, timeout=30)
