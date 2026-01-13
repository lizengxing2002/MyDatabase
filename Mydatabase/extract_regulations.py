"""
医疗器械法规文本与元数据抽取脚本 (V5 - 支持 Excel)

功能概述：
- [V5] 添加对 .xlsx 文件的支持
- [V4] 引入 'antiword' 作为 .doc 文件的首选解析器，Tika 作为备选。
  - 'antiword' 更稳定，不依赖 Java，可通过 conda (conda install -c conda-forge antiword) 安装。
- 提取全文纯文本内容
- [V2] 强化元数据抽取（RegEx 已验证有效）。

依赖：
- antiword (推荐, 用于 .doc)
- python-docx
- PyMuPDF / fitz
- tika (备选, 用于 .doc)
- openpyxl (用于 .xlsx)
"""

from __future__ import annotations

import json
import sys
import argparse
import re
import subprocess  # [V4] 引入 subprocess
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

# --- 依赖检查 ---
ANTIWORD_AVAILABLE = False  # [V4] 全局变量，检查 antiword 是否可用

try:
    import fitz  # PyMuPDF
except Exception as e:
    fitz = None
    FITZ_IMPORT_ERROR = str(e)

try:
    import docx  # python-docx
except Exception as e:
    docx = None
    DOCX_IMPORT_ERROR = str(e)

try:
    from tika import parser as tika_parser  # Apache Tika
    print("Tika 库导入成功 (将作为 .doc 解析的备选方案)。", file=sys.stderr)
except Exception as e:
    tika_parser = None
    TIKA_IMPORT_ERROR = str(e)
    print(
        f"警告: Tika 库导入失败: {e}。\n"
        "Tika 备选方案将不可用。",
        file=sys.stderr,
    )

try:
    import openpyxl  # 用于 Excel 文件
    print("openpyxl 库导入成功 (将用于 .xlsx 文件解析)。", file=sys.stderr)
except Exception as e:
    openpyxl = None
    OPENPYXL_IMPORT_ERROR = str(e)
    print(
        f"警告: openpyxl 库导入失败: {e}。\n"
        "Excel 文件解析将不可用。",
        file=sys.stderr,
    )

# ------------------------------ 文本读取 (V5 添加 Excel 支持) ------------------------------
def _extract_text_from_pdf(file_path: Path) -> str:
    """从 PDF 文件中提取全文纯文本 - 修复版本"""
    
    # 首先尝试 fitz
    if fitz is not None:
        doc = None
        try:
            doc = fitz.open(str(file_path))
            text_parts: List[str] = []
            
            for page_num, page in enumerate(doc):
                try:
                    text = page.get_text("text")
                    if text and text.strip():
                        text_parts.append(text.strip())
                    else:
                        # 如果常规文本提取失败，尝试其他方法
                        text = page.get_text("words")
                        if text:
                            # 如果是单词列表，重新组合
                            words_text = " ".join([word[4] for word in text if word[4].strip()])
                            if words_text.strip():
                                text_parts.append(words_text.strip())
                except Exception as page_error:
                    print(f"警告: 提取 {file_path.name} 第{page_num+1}页文本失败: {page_error}", file=sys.stderr)
                    continue
            
            if doc:
                doc.close()
                
            if text_parts:
                full_text = "\n".join(text_parts)
                if full_text.strip():
                    return full_text.strip()
                    
            print(f"Info: fitz 为 {file_path.name} 返回空内容或无文本，尝试 Tika...", file=sys.stderr)
            
        except Exception as e_fitz:
            if doc:
                try:
                    doc.close()
                except:
                    pass
            error_type = type(e_fitz).__name__
            print(f"警告: PyMuPDF(fitz) 解析 {file_path.name} 失败 [{error_type}]: {e_fitz}。尝试 Tika...", file=sys.stderr)
    
    # 然后尝试 Tika
    if tika_parser is not None:
        try:
            # 配置Tika内存设置
            import os
            if 'TIKA_JAVA_ARGS' not in os.environ:
                os.environ['TIKA_JAVA_ARGS'] = '-Xmx2g -Djava.awt.headless=true'
                
            parsed = tika_parser.from_file(str(file_path))
            content = parsed.get("content")
            status = parsed.get("status")
            
            if status == 200 and content and content.strip():
                return content.strip()
            else:
                raise RuntimeError(f"Tika返回空内容，状态码: {status}, 内容长度: {len(content) if content else 0}")
                
        except Exception as e_tika:
            raise RuntimeError(f"PDF处理失败 {file_path.name}: fitz和Tika均失败 - {str(e_tika)[:200]}")
    
    raise ImportError(f"无法处理PDF {file_path.name}: 无可用解析器")


def _extract_text_from_docx(file_path: Path) -> str:
    """从 DOCX 文件中提取全文纯文本。 (同 V1)"""
    if docx is not None:
        document = docx.Document(str(file_path))
        text_parts: List[str] = []
        for p in document.paragraphs:
            if p.text:
                text_parts.append(p.text)
        for tbl in document.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    if cell.text:
                        text_parts.append(cell.text)
        return "\n".join(text_parts).strip()

    try:
        with zipfile.ZipFile(str(file_path)) as zf:
            with zf.open("word/document.xml") as f:
                xml_bytes = f.read()
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        root = ET.fromstring(xml_bytes)
        texts = [el.text for el in root.findall(".//w:t", ns) if el.text]
        return "\n".join(texts).strip()
    except Exception as e:
        raise ImportError(
            f"无法解析 DOCX，且 python-docx 不可用；ZIP 解析失败: {e} "
            f"(原始错误: {DOCX_IMPORT_ERROR})"
        )


def _extract_text_from_doc(file_path: Path) -> str:
    """[V4] 从老旧 DOC 文件中提取全文纯文本。

    策略1 (优先): 使用 antiword (需 conda install -c conda-forge antiword)
    策略2 (备选): 使用 Tika (依赖 Java)
    """
    global ANTIWORD_AVAILABLE
    
    # 策略 1: 尝试 antiword
    if ANTIWORD_AVAILABLE:
        try:
            # -m UTF-8: 强制输出为 UTF-8
            result = subprocess.run(
                ["antiword", "-m", "UTF-8", str(file_path)],
                capture_output=True,
                text=True,
                check=True,
                encoding="utf-8",
                timeout=30  # 添加超时防止卡死
            )
            if result.stdout and result.stdout.strip():
                return result.stdout.strip()
            else:
                print(f"Info: antiword 为 {file_path.name} 返回空内容", file=sys.stderr)
        except FileNotFoundError:
            print("警告: 'antiword' 命令未找到。请运行 'conda install -c conda-forge antiword'", file=sys.stderr)
            ANTIWORD_AVAILABLE = False
        except subprocess.TimeoutExpired:
            print(f"警告: antiword 解析 {file_path.name} 超时", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            print(f"Info: antiword 解析 {file_path.name} 失败: {e.stderr}", file=sys.stderr)
        except Exception as e:
            print(f"Info: antiword 发生未知错误 {file_path.name}: {e}", file=sys.stderr)
            
    # 策略 2: 回退到 Tika
    if tika_parser is not None:
        try:
            import os
            if 'TIKA_JAVA_ARGS' not in os.environ:
                os.environ['TIKA_JAVA_ARGS'] = '-Xmx2g -Djava.awt.headless=true'
                
            parsed = tika_parser.from_file(str(file_path))
            content = parsed.get("content")
            status = parsed.get("status")
            if status == 200 and content and content.strip():
                print(f"Info: {file_path.name} 由 Tika 备选方案成功解析。", file=sys.stderr)
                return content.strip()
            else:
                raise RuntimeError(f"Tika 备选方案解析失败，状态码: {status}，内容: {'(空)' if not content else '(有内容)'}")
        except Exception as e_tika:
            raise RuntimeError(
                f".doc 解析失败 {file_path.name}: antiword 和 Tika 均失败。Tika 错误: {e_tika}"
            )
            
    # 如果 antiword 和 tika 都不可用
    raise ImportError(
        f"无法处理 .doc {file_path.name}。antiword 不可用，Tika 也不可用: {TIKA_IMPORT_ERROR}"
    )


def _extract_text_from_xlsx(file_path: Path) -> str:
    """[V5] 从 Excel 文件中提取文本内容。
    
    策略: 读取所有工作表的所有单元格，合并为文本。
    """
    if openpyxl is None:
        raise ImportError(f"无法处理 Excel 文件 {file_path.name}: openpyxl 不可用 - {OPENPYXL_IMPORT_ERROR}")
    
    try:
        workbook = openpyxl.load_workbook(str(file_path), data_only=True)
        text_parts: List[str] = []
        
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            sheet_text_parts: List[str] = []
            
            # 添加工作表名称作为标题
            sheet_text_parts.append(f"【工作表: {sheet_name}】")
            
            # 遍历所有有数据的行
            for row in sheet.iter_rows(values_only=True):
                row_text_parts: List[str] = []
                for cell_value in row:
                    if cell_value is not None:
                        cell_text = str(cell_value).strip()
                        if cell_text:
                            row_text_parts.append(cell_text)
                
                if row_text_parts:
                    sheet_text_parts.append(" | ".join(row_text_parts))
            
            if len(sheet_text_parts) > 1:  # 不止有工作表名称
                text_parts.append("\n".join(sheet_text_parts))
        
        workbook.close()
        
        if text_parts:
            full_text = "\n\n".join(text_parts)
            return full_text.strip()
        else:
            return "Excel文件无文本内容"
            
    except Exception as e:
        error_type = type(e).__name__
        raise RuntimeError(f"Excel解析失败 {file_path.name} [{error_type}]: {e}")


def extract_full_text(file_path: Path) -> str:
    """根据扩展名选择合适的读取方式并返回全文文本。"""
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        return _extract_text_from_pdf(file_path)
    elif ext == ".docx":
        return _extract_text_from_docx(file_path)
    elif ext == ".doc":
        return _extract_text_from_doc(file_path)
    elif ext == ".xlsx":
        return _extract_text_from_xlsx(file_path)
    else:
        raise ValueError(f"不支持的文件类型: {ext}")


# ------------------------------ 正则抽取 (V2 修正 - 已验证) ------------------------------
# 1) 文号（document_id）
DOCUMENT_ID_PATTERNS = [
    r"([\u4e00-\u9fffA-Za-z]{2,30}〔[\s\n]*\d{4}〔\s\n]*〕[\s\n]*\d{1,4}[\s\n]*号)",
    r"([\u4e00-\u9fffA-Za-z]{2,30}（[\s\n]*\d{4}[\s\n]*）[\s\n]*\d{1,4}[\s\n]*号)",
    r"([\u4e00-\u9fffA-Za-z]{2,30}\([\s\n]*\d{4}[\s\n]*\)[\s\n]*\d{1,4}[\s\n]*号)",
    r"([\u4e00-\u9fffA-Za-z]{2,30}\d{4}年第\d{1,4}号)",
    r"[（\(]([\u4e00-\u9fffA-Za-z]{2,30}〔[\s\n]*\d{4}[\s\n]*〕[\s\n]*\d{1,4}[\s\n]*号)[）\)]",
]


def extract_document_id(text: str) -> Optional[str]:
    """用正则在全文中提取文号（返回第一个匹配项）。"""
    for patt in DOCUMENT_ID_PATTERNS:
        m = re.search(patt, text)
        if m:
            doc_id = m.group(1).strip()
            return re.sub(r'[\s\n]+', '', doc_id)
    return None


# 2) 发布日期（publish_date）
DATE_PATTERNS_PRIORITY = [
    r"发布[日时]期?[：:]\s*(\d{4}年\s*\d{1,2}月\s*\d{1,2}日)",
    r"发布[日时]期?[：:]\s*(\d{4}-\d{1,2}-\d{1,2})",
]

DATE_PATTERNS_FALLBACK = [
    r"\b(\d{4}年\s*\d{1,2}月\s*\d{1,2}日)\b",
    r"\b(\d{4}-\d{1,2}-\d{1,2})\b",
]


def _normalize_date(date_str: str) -> Optional[str]:
    """将日期字符串标准化为 YYYY-MM-DD。"""
    date_str = date_str.strip()
    m = re.match(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日$", date_str)
    if m:
        y, mo, d = m.groups()
        return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
    
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", date_str)
    if m:
        y, mo, d = m.groups()
        return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
    return None


def extract_publish_date(text: str) -> Optional[str]:
    """提取发布日期，返回标准化 YYYY-MM-DD 字符串或 None。"""
    for patt in DATE_PATTERNS_PRIORITY:
        m = re.search(patt, text)
        if m:
            normalized = _normalize_date(m.group(1))
            if normalized:
                return normalized

    all_dates: List[str] = []
    for patt in DATE_PATTERNS_FALLBACK:
        all_dates.extend(re.findall(patt, text))

    if all_dates:
        for date_str in reversed(all_dates):
            normalized = _normalize_date(date_str)
            if normalized:
                return normalized
    return None


# 3) 标题（title）
TITLE_KEYWORDS = "通知|公告|通告|决定|意见|方案|指南|工作要求|报告"
TITLE_PRIMARY_PATTERN = re.compile(
    rf"^\s*.*?关于.*?(?:{TITLE_KEYWORDS})\s*$",
    re.MULTILINE,
)
TITLE_FALLBACK_PATTERN = re.compile(
    rf"^[\u4e00-\u9fff\s《》“”〈〉\-\(\)（）〔〕、，：；——·•]{{8,}}(?:{TITLE_KEYWORDS})\s*$",
    re.MULTILINE,
)


def extract_title(text: str, file_path: Path) -> Optional[str]:
    """
    [V2] 提取标题：
    策略1 (优先)：使用文件名 (stem) 作为标题。
    策略2 (备选)：使用 RegEx 匹配正文前 60 行。
    """
    filename_title = file_path.stem
    if filename_title:
        cleaned_title = re.sub(r"^[附件\d\s\.]+", "", filename_title).strip()
        if cleaned_title:
            return cleaned_title

    lines: List[str] = [ln.strip() for ln in text.splitlines() if ln.strip()][:60]
    head_text = "\n".join(lines)

    m = TITLE_PRIMARY_PATTERN.search(head_text)
    if m:
        return m.group(0).strip()

    m = TITLE_FALLBACK_PATTERN.search(head_text)
    if m:
        return m.group(0).strip()

    return None


def extract_metadata(full_text: str, file_path: Path) -> Dict[str, Optional[str]]:
    """聚合三个元数据抽取。"""
    title = extract_title(full_text, file_path)
    document_id = extract_document_id(full_text)
    publish_date = extract_publish_date(full_text)
    
    if not full_text:
        print(f"警告: {file_path.name} 的 full_text 为空，无法提取元数据。", file=sys.stderr)
    else:
        # 仅当文件 *不是* 附件/计划时，才打印缺失信息
        if "项目" not in title and "安排" not in title and "规范" not in title and "规则" not in title and "要求" not in title:
            if not document_id:
                print(f"Info: 未能从 (主文件?) {file_path.name} 提取 [Document ID]", file=sys.stderr)
            if not publish_date:
                print(f"Info: 未能从 (主文件?) {file_path.name} 提取 [Publish Date]", file=sys.stderr)
            
    return {
        "title": title,
        "document_id": document_id,
        "publish_date": publish_date,
    }


# ------------------------------ 目录处理 ------------------------------
SUPPORTED_EXTS = {".pdf", ".docx", ".doc", ".xlsx"}  # [V5] 添加 .xlsx


def process_file(file_path: Path) -> Dict[str, Optional[str]]:
    """处理单个文件，返回结构化结果。"""
    result: Dict[str, Optional[str]] = {
        "filename": file_path.name,
        "file_path": str(file_path.resolve()),
        "status": None,
        "metadata": {"title": None, "document_id": None, "publish_date": None},
        "full_text": None,
    }

    if file_path.suffix.lower() not in SUPPORTED_EXTS:
        result["status"] = "skipped"
        return result

    try:
        full_text = extract_full_text(file_path)
        metadata = extract_metadata(full_text, file_path)
        result["status"] = "success"
        result["metadata"] = metadata
        result["full_text"] = full_text
        
        if not full_text:
             print(f"警告: {file_path.name} 成功解析，但内容为空。", file=sys.stderr)

    except Exception as e:
        print(f"严重错误: 处理 {file_path.name} 失败: {e}", file=sys.stderr)
        result["status"] = "error"
        result["metadata"] = {"title": None, "document_id": None, "publish_date": None}
        result["full_text"] = None

    return result


def process_directory(folder_path: str | Path) -> List[Dict[str, Optional[str]]]:
    """遍历目录，处理每个法规文件并返回列表。"""
    global ANTIWORD_AVAILABLE # [V4] 引用全局变量
    
    base = Path(folder_path)
    if not base.exists() or not base.is_dir():
        print(f"错误: 目录不存在或不可用：{folder_path}", file=sys.stderr)
        raise FileNotFoundError(f"目录不存在或不可用：{folder_path}")

    # [V4] 在开始时检查一次 antiword
    try:
        subprocess.run(["antiword", "-h"], capture_output=True, check=True, timeout=10)
        ANTIWORD_AVAILABLE = True
        print("Info: 'antiword' 已找到，将作为 .doc 文件的首选解析器。", file=sys.stderr)
    except Exception:
        ANTIWORD_AVAILABLE = False
        print("警告: 'antiword' 命令未找到或不可用。将回退到 Tika (可能失败)。", file=sys.stderr)
        print("     -> 建议: conda install -c conda-forge antiword", file=sys.stderr)


    results: List[Dict[str, Optional[str]]] = []
    
    files_to_process = [
        p for p in base.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    ]
    
    print(f"开始处理: 在 {folder_path} 中找到 {len(files_to_process)} 个支持的文件。", file=sys.stderr)

    for p in files_to_process:
        results.append(process_file(p))
    return results


def _print_summary(results: List[Dict[str, Optional[str]]]) -> None:
    """可选：打印汇总信息到控制台。"""
    total = len(results)
    successes = sum(1 for r in results if r.get("status") == "success")
    errors = sum(1 for r in results if r.get("status") == "error")
    skipped = total - successes - errors
    
    print("--------------------", file=sys.stderr)
    print(f"处理完成：总计 {total} 个文件", file=sys.stderr)
    print(f"  成功: {successes}", file=sys.stderr)
    print(f"  失败 (Error): {errors}", file=sys.stderr)
    print(f"  跳过 (Skipped): {skipped}", file=sys.stderr)
    print("--------------------", file=sys.stderr)


if __name__ == "__main__":
    DEFAULT_DIR = "/ssd7tb1/lizengxing/Mydatabase/pdf_data"
    DEFAULT_OUTPUT = "/ssd7tb1/lizengxing/Mydatabase/regulations_extracted.json"

    parser = argparse.ArgumentParser(description="医疗器械法规抽取：读取PDF/DOCX/DOC/XLSX并提取元数据+全文")
    parser.add_argument(
        "folder",
        nargs="?",
        default=DEFAULT_DIR,
        help="待处理的法规目录（默认为系统预设路径）",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"输出JSON文件路径 (默认: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="同时将JSON结果打印到标准输出（默认不打印，只保存到文件）",
    )
    args = parser.parse_args()

    res = process_directory(args.folder)
    _print_summary(res)

    out_path = Path(args.output)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print(f"结果已保存到：{out_path}", file=sys.stderr)
    except Exception as e:
        print(f"错误: 无法写入结果文件 {out_path}: {e}", file=sys.stderr)

    if args.stdout:
        print(json.dumps(res, ensure_ascii=False, indent=2))