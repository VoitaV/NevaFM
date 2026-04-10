import os
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse, unquote

def extract_mp3_from_wayback_page(page_url):
    """
    Парсит архивную страницу Wayback Machine и извлекает все MP3 
    из WordPress-плееров (wp-audio-shortcode)
    """
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    
    try:
        print(f"🌐 Загрузка: {page_url}")
        resp = requests.get(page_url, headers=headers, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"❌ Ошибка загрузки страницы: {e}")
        return []

    soup = BeautifulSoup(resp.text, 'html.parser')
    mp3_set = set()  # Используем set для авто-удаления дублей

    # 1. Теги <audio> с атрибутом src
    for audio in soup.find_all('audio', src=True):
        src = audio['src'].strip()
        if src.lower().endswith('.mp3'):
            mp3_set.add(src)

    # 2. Теги <source> внутри <audio>
    for audio in soup.find_all('audio'):
        for source in audio.find_all('source', src=True):
            src = source['src'].strip()
            if src.lower().endswith('.mp3'):
                mp3_set.add(src)

    # 3. Резервные <a> внутри <audio> (fallback для старых браузеров)
    for audio in soup.find_all('audio'):
        for link in audio.find_all('a', href=True):
            href = link['href'].strip()
            if href.lower().endswith('.mp3'):
                mp3_set.add(href)

    # 4. Дополнительная страховка: ищем все .mp3 в тексте страницы (регулярка)
    #    Иногда плееры рендерятся через JS, и ссылки могут быть "спрятаны"
    mp3_pattern = re.compile(r'https?://[^\s\'"<>]+\.mp3', re.I)
    for match in mp3_pattern.findall(resp.text):
        clean_url = match.strip(')"\'>')
        if 'neva.fm' in clean_url or 'web.archive.org' in clean_url:
            mp3_set.add(clean_url)

    return list(mp3_set)


def get_clean_filename(url):
    """
    Извлекает читаемое имя файла из архивного URL:
    Пример: 
    https://web.archive.org/web/20170227092626oe_/http://www.neva.fm/media/uploads/2015/02/BEASTS_526.mp3
    → BEASTS_526.mp3
    """
    # Удаляем префикс Wayback Machine, если есть
    if 'web.archive.org' in url:
        # Ищем оригинальный URL после суффикса вида /20170227092626oe_/ или /20161003165010/
        match = re.search(r'/web/\d+[a-zA-Z]*_?/(https?://.+\.mp3)', url, re.I)
        if match:
            url = match.group(1)
    
    # Извлекаем имя файла из пути
    parsed = urlparse(url)
    filename = os.path.basename(unquote(parsed.path))
    
    # Очищаем от лишних символов и предотвращаем path traversal
    filename = re.sub(r'[^\w\.\-\_]', '_', filename)
    # Дополнительная защита: убираем ведущие точки и слеши
    filename = re.sub(r'^[\.\\/]+', '', filename)
    return filename if filename else f"track_{hash(url) % 10000}.mp3"

def get_original_mp3_url(url):
    """Возвращает оригинальный URL MP3, если передан Wayback-снимок."""
    if 'web.archive.org' in url:
        match = re.search(r'/web/\d+[a-zA-Z]*_?/(https?://.+)$', url, re.I)
        if match:
            return match.group(1)

        parsed = urlparse(url)
        path = parsed.path
        parts = path.split('/', 4)
        if len(parts) >= 5:
            candidate = parts[4]
            if candidate.startswith(('http://', 'https://')):
                return unquote(candidate)

    return url


def find_wayback_snapshots(original_url, limit=8):
    """Ищет доступные снимки Wayback для конкретного MP3 URL."""
    api_url = 'https://web.archive.org/cdx/search/cdx'
    params = {
        'url': original_url,
        'output': 'json',
        'filter': 'statuscode:200',
        'collapse': 'digest',
        'limit': str(limit),
        'sort': 'reverse'
    }
    headers = {'User-Agent': 'Mozilla/5.0'}

    try:
        resp = requests.get(api_url, params=params, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        print(f"⚠️ Не удалось получить список снепшотов Wayback: {e}")
        return []

    if len(data) <= 1:
        return []

    snapshots = []
    for row in data[1:]:
        if len(row) >= 2:
            timestamp = row[1]
            snapshots.append(f"https://web.archive.org/web/{timestamp}/{original_url}")
    return snapshots


def build_mp3_candidates(url):
    """Строит список вариантов URL для скачивания MP3."""
    original_url = get_original_mp3_url(url)
    candidates = []

    if 'web.archive.org' in url:
        candidates.append(url)

    if original_url not in candidates:
        candidates.append(original_url)

    if original_url:
        snapshots = find_wayback_snapshots(original_url)
        for snapshot in snapshots:
            if snapshot not in candidates:
                candidates.append(snapshot)

    return candidates

def download_mp3s(urls, save_dir='bestiary_archive'):
    """Скачивает файлы с прогрессом, логированием и защитой от повторов"""
    # Нормализуем и проверяем save_dir
    save_dir = os.path.normpath(save_dir)
    if os.path.isabs(save_dir) or save_dir.startswith('..') or '\\' in save_dir or '/' in save_dir[:1] == '/':
        print(f"⚠️ Ненадежный путь сохранения: {save_dir}. Использую 'bestiary_archive'.")
        save_dir = 'bestiary_archive'
    os.makedirs(save_dir, exist_ok=True)
    headers = {'User-Agent': 'Mozilla/5.0'}

    for idx, url in enumerate(urls, 1):
        filename = get_clean_filename(url)
        filepath = os.path.join(save_dir, filename)
        
        if os.path.exists(filepath):
            print(f"⏭️ Уже есть: {filename}")
            continue

        candidates = build_mp3_candidates(url)
        success = False

        for attempt, candidate in enumerate(candidates, 1):
            prefix = f"\n⬇️ [{idx}/{len(urls)}] {filename}" if attempt == 1 else f"\n   Пробую альтернативный снепшот ({attempt}/{len(candidates)})"
            print(prefix)
            print(f"   URL: {candidate[:80]}...")

            try:
                resp = requests.get(candidate, headers=headers, stream=True, timeout=60)
                resp.raise_for_status()

                total = int(resp.headers.get('content-length', 0))
                # Проверяем размер файла (макс 100 MB)
                max_size = 100 * 1024 * 1024
                if total and total > max_size:
                    print(f"⚠️ Файл слишком большой ({total / 1024 / 1024:.1f} MB > 100 MB). Пропускаю.")
                    continue

                downloaded = 0
                with open(filepath, 'wb') as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total and downloaded % (1024*1024) == 0:
                                pct = downloaded / total * 100
                                print(f"   📥 {pct:.1f}% ({downloaded//1024} KB)", end='\r')

                size_mb = os.path.getsize(filepath) / 1024 / 1024
                print(f"\n✅ Сохранено: {filename} ({size_mb:.1f} MB)")
                success = True
                break

            except requests.exceptions.HTTPError as e:
                if e.response.status_code == 404:
                    print(f"⚠️ 404: {candidate}")
                    continue
                print(f"❌ HTTP ошибка: {e}")
                continue
            except requests.RequestException as e:
                print(f"❌ Ошибка сети: {e}")
                continue
            except Exception as e:
                print(f"⚠️ Неожиданная ошибка: {type(e).__name__}: {e}")
                continue
            finally:
                time.sleep(2)

        if not success:
            print(f"⚠️ Не удалось скачать: {filename}. Проверьте другие снепшоты или оригинальный URL.")


if __name__ == '__main__':
    archive_url = input("Введите URL архива Wayback Machine или прямой URL страницы: ").strip()
    if not archive_url:
        print("⚠️ URL не введен. Выход.")
        exit(1)
    
    # Проверяем URL на безопасность
    parsed = urlparse(archive_url)
    if parsed.scheme not in ('http', 'https'):
        print("⚠️ Разрешены только HTTP/HTTPS URL. Выход.")
        exit(1)
    
    save_dir = input("Введите название папки для сохранения (по умолчанию bestiary_archive): ").strip()
    if not save_dir:
        save_dir = 'bestiary_archive'

    print("\n🔍 Поиск аудиофайлов на странице...")
    mp3_links = extract_mp3_from_wayback_page(archive_url)
    
    if not mp3_links:
        print("\n⚠️ Не найдено ни одного .mp3")
        print("\n💡 Советы:")
        print("   • Откройте страницу в браузере → F12 → Network → Media")
        print("   • Проверьте, не подгружаются ли файлы через JS")
        print("   • Попробуйте другой снепшот даты в Wayback Machine")
    else:
        print(f"\n🎧 Найдено: {len(mp3_links)} файл(ов)")
        for i, link in enumerate(mp3_links, 1):
            print(f"   {i}. {get_clean_filename(link)}")
        
        confirm = input("\nНачать скачивание? (y/n): ").strip().lower()
        if confirm == 'y':
            download_mp3s(mp3_links, save_dir=save_dir)
            print(f"\n🏁 Готово! Файлы в папке: ./{save_dir}/")
        else:
            print("⏹ Отменено пользователем")