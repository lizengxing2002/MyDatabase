import json
import requests

# 配置信息
ES_URL = "http://127.0.0.1:9200"
INDEX_NAME = "regulations_metadata"
JSON_PATH = "/ssd7tb1/lizengxing/Mydatabase/regulations_extracted.json"

def run_patch():
    print(f"🚀 开始通过 HTTP 直接修复 ES 索引...")

    # 1. 检查连通性
    try:
        resp = requests.get(ES_URL, timeout=5)
        print(f"✅ ES 服务在线: {resp.json()['version']['number']}")
    except Exception as e:
        print(f"❌ 无法连接 ES: {e}")
        return

    # 2. 创建索引 (如果不存在)
    # 检查索引是否存在
    check_resp = requests.get(f"{ES_URL}/{INDEX_NAME}")
    if check_resp.status_code == 404:
        print(f"ℹ️ 索引不存在，正在创建...")
        create_resp = requests.put(f"{ES_URL}/{INDEX_NAME}", json={
            "settings": {"number_of_shards": 1, "number_of_replicas": 0}
        })
        print(f"✅ 创建索引结果: {create_resp.status_code}")
    else:
        print(f"✅ 索引 {INDEX_NAME} 已存在")

    # 3. 读取 JSON 并批量写入
    with open(JSON_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    valid_entries = [e for e in data if e.get("status") == "success"]
    print(f"📦 准备写入 {len(valid_entries)} 条文档...")

    success_count = 0
    for entry in valid_entries:
        doc = {
            "title": (entry.get("metadata") or {}).get("title"),
            "document_id": (entry.get("metadata") or {}).get("document_id"),
            "publish_date": (entry.get("metadata") or {}).get("publish_date"),
            "file_path": entry.get("file_path"),
            "filename": entry.get("filename"),
        }
        # 使用文件名做 ID，处理特殊字符
        import urllib.parse
        doc_id = entry.get("filename", "unknown").strip()
        encoded_id = urllib.parse.quote(doc_id, safe='')

        try:
            # 直接发送 PUT 请求到 ES
            r = requests.put(f"{ES_URL}/{INDEX_NAME}/_doc/{encoded_id}", json=doc, timeout=10)
            if r.status_code in [200, 201]:
                success_count += 1
            else:
                print(f"⚠️ 写入失败 [{doc_id}]: {r.text}")
        except Exception as e:
            print(f"❌ 网络错误: {e}")

    # 4. 刷新并验证
    requests.post(f"{ES_URL}/{INDEX_NAME}/_refresh")
    count_resp = requests.get(f"{ES_URL}/{INDEX_NAME}/_count").json()
    
    print(f"\n" + "="*30)
    print(f"🏆 补丁运行完成！")
    print(f"成功导入: {success_count} 条数据")
    print(f"ES 索引当前文档总数: {count_resp.get('count', 0)}")
    print("="*30)

if __name__ == "__main__":
    run_patch()