import time
import sys
import logging
import json
import hashlib
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qs
import csv
import pickle
import random
from selenium.webdriver.common.by import By
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from bs4 import BeautifulSoup
try:
    from selenium.webdriver import Chrome, ChromeOptions
except ImportError:
    sys.exit("Пожалуйста, установите зависимости: pip install selenium beautifulsoup4")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s', handlers=[logging.StreamHandler(sys.stdout)])
log = logging.getLogger()

CSV_DELIMITER = ';'
FIELDNAMES = ['id', 'author', 'published_at', 'rating', 'helpful', 'comment']
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"

def ensure_csv_header(fn):
    p = Path(fn)
    if not p.exists() or p.stat().st_size == 0:
        with open(fn, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES, delimiter=CSV_DELIMITER)
            writer.writeheader()

def append_rows_to_csv(fn, rows):
    if not rows: return
    ensure_csv_header(fn)
    try:
        with open(fn, 'a', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES, delimiter=CSV_DELIMITER)
            writer.writerows(rows)
    except PermissionError:
        log.error(f"\n Ошибка: Не могу записать в файл {fn}. Закройте его и перезапустите скрипт.")
        time.sleep(10); raise

def load_checkpoint(checkpoint_file):
    p = Path(checkpoint_file)
    if not p.exists(): return {"last_index": 0, "seen_hashes": set(), "last_url": ""}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        data['seen_hashes'] = set(data.get('seen_hashes', []))
        return data
    except (json.JSONDecodeError, FileNotFoundError):
        return {"last_index": 0, "seen_hashes": set(), "last_url": ""}

def save_checkpoint(checkpoint_file, last_index, seen_hashes, last_url):
    data = {"last_index": last_index, "seen_hashes": list(seen_hashes), "last_url": last_url}
    Path(checkpoint_file).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def format_ozon_date(date_str):
    if not date_str:
        return ""
    
    months = {
        'января': '01', 'февраля': '02', 'марта': '03', 'апреля': '04', 'мая': '05', 'июня': '06',
        'июля': '07', 'августа': '08', 'сентября': '09', 'октября': '10', 'ноября': '11', 'декабря': '12'
    }
    
    clean_str = date_str.replace("изменен", "").strip()
    parts = clean_str.split()
    if len(parts) != 3: return date_str
    day, month_name, year = parts
    day = day.zfill(2)
    month_num = months.get(month_name.lower())
    if not month_num: return date_str
    return f"{day}.{month_num}.{year}"


def parse_reviews_from_html(page_source, seen_hashes, last_index, csv_file):
    soup = BeautifulSoup(page_source, 'html.parser')
    rows_to_add = []
    review_blocks = soup.select('div[data-review-uuid]')
    
    for review_block in review_blocks:
        try:
            uuid = review_block.get('data-review-uuid')
            if uuid in seen_hashes: continue

            author_tag = review_block.select_one('span[class*="ll2"], span[class*="l2l"]')
            author = author_tag.get_text(strip=True) if author_tag else "Аноним"
            
            if author == "Пользователь предпочёл скрыть свои данные":
                author = "Аноним"

            date_tag = review_block.select_one('div[class*="ol3"], div[class*="o4l"]')
            date_text = date_tag.get_text(strip=True) if date_tag else ""
            formatted_date = format_ozon_date(date_text)

            rating = len(review_block.select('svg[style*="--graphicRating"]'))
            
            comment_tags = review_block.select('span[class*="lo5"], span[class*="l5o"]')
            comment = " ".join([c.get_text(strip=True) for c in comment_tags])

            helpful_text = "Да: 0 / Нет: 0"
            helpful_container = review_block.find(lambda tag: tag.name == 'div' and "Вам помог этот отзыв?" in tag.get_text())
            if helpful_container:
                buttons = helpful_container.find_all('button')
                if len(buttons) >= 2:
                    like_text, dislike_text = buttons[0].get_text(strip=True), buttons[1].get_text(strip=True)
                    likes = ''.join(filter(str.isdigit, like_text)) or 0
                    dislikes = ''.join(filter(str.isdigit, dislike_text)) or 0
                    helpful_text = f"Да: {likes} / Нет: {dislikes}"

            last_index += 1
            rec = {
                'id': last_index, 
                'author': author, 
                'published_at': formatted_date, 
                'rating': rating, 
                'helpful': helpful_text, 
                'comment': comment
            }
            rows_to_add.append(rec)
            seen_hashes.add(uuid)
        except Exception as err:
            log.warning(f"  -- Ошибка обработки блока отзыва: {err}")

    if rows_to_add: append_rows_to_csv(csv_file, rows_to_add)
    return len(rows_to_add), seen_hashes, last_index

def update_cookies():
    log.info("Открываю браузер для входа...")
    visible_options = ChromeOptions()
    visible_options.add_argument(f"user-agent={USER_AGENT}")
    visible_options.add_argument("--disable-blink-features=AutomationControlled")
    driver = None
    try:
        driver = Chrome(options=visible_options)
        driver.get("https://www.ozon.ru/my/auth")
        input("\n!!! ВОЙДИТЕ В АККАУНТ в открывшемся браузере, затем нажмите Enter в этой консоли...")
        pickle.dump(driver.get_cookies(), open("cookies.pkl", "wb"))
        log.info(" Куки сохранены в файл cookies.pkl.")
    except Exception as e:
        log.error(f"Произошла ошибка при обновлении cookies: {e}")
    finally:
        if driver:
            driver.quit()
        log.info("Готово, можно запускать парсинг из главного меню.")


def start_parsing():
    if not Path("cookies.pkl").exists():
        log.error(" Файл cookies.pkl не найден. Сначала обновите куки (пункт 2 в меню).")
        return

    product_url = input("Введите ссылку на товар: ").strip()
    if not product_url: 
        log.error("Ошибка: Ссылка не может быть пустой.")
        return
        
    output_file_name_base = input("Введите имя выходного файла (без .csv): ").strip()
    if not output_file_name_base:
        log.error("Ошибка: Имя файла не может быть пустым.")
        return
    
    csv_file = f"{output_file_name_base}.csv"
    checkpoint_file = f"{output_file_name_base}_checkpoint.json"

    parsed_product_url = urlparse(product_url)
    path_parts = parsed_product_url.path.strip('/').split('/')
    if path_parts and path_parts[-1] == 'reviews': path_parts.pop()
    path_parts.append('reviews')
    base_path = '/'.join(path_parts)
    reviews_page_url = urlunparse(parsed_product_url._replace(path=base_path, query=''))
    
    log.info(f"Страница отзывов для парсинга: {reviews_page_url}")
    log.info(f"Файл для сохранения: {csv_file}")
    log.info(f"Файл чекпоинта: {checkpoint_file}")

    cp = load_checkpoint(checkpoint_file)
    last_index, seen_hashes = cp["last_index"], cp["seen_hashes"]
    start_url = cp.get("last_url") or reviews_page_url
    
    log.info(f"Возобновляю работу. Последний ID: {last_index}, уникальных отзывов: {len(seen_hashes)}")
    log.info("Запускаю парсер в фоновом режиме...")
    
    driver = None
    try:
        options = ChromeOptions()
        options.add_argument(f"user-agent={USER_AGENT}")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option('useAutomationExtension', False)
        options.add_argument('--headless=new')
        options.add_argument('--blink-settings=imagesEnabled=false')
        options.add_experimental_option("prefs", {"profile.managed_default_content_settings.images": 2})
        options.add_argument("--window-size=1280,720")
        options.add_argument('--log-level=3')
        options.page_load_strategy = 'none'
        
        driver = Chrome(options=options)
        driver.get("https://www.ozon.ru/")
        cookies = pickle.load(open("cookies.pkl", "rb"))
        for cookie in cookies:
            driver.add_cookie(cookie)

        current_url = start_url
        
        try:
            query_params = parse_qs(urlparse(start_url).query)
            page_num = int(query_params.get('page', ['1'])[0])
        except (ValueError, IndexError):
            page_num = 1

        visited_urls = set()
        zero_new_reviews_streak = 0
        
        while True:
            if current_url in visited_urls:
                log.info("Обнаружен повтор URL, Ozon зациклил страницы. Завершаю работу.")
                break
            visited_urls.add(current_url)

            log.info(f"[{page_num}] Загружаю страницу...")
            driver.get(current_url)
            
            try:
                start_time = time.monotonic()
                WebDriverWait(driver, 45).until(
                    lambda d: "antibot" not in d.title.lower() and "доступ ограничен" not in d.title.lower()
                )
                wait_duration = time.monotonic() - start_time
                
                if wait_duration > 2.0:
                    log.info(f"  -> Проверка Antibot пройдена за {wait_duration:.1f}с.")

                WebDriverWait(driver, 20).until(
                    EC.visibility_of_element_located((By.CSS_SELECTOR, 'div[data-review-uuid]'))
                )
            except TimeoutException:
                if "antibot" in driver.title.lower() or "доступ ограничен" in driver.title.lower():
                    log.error("!!! Не удалось пройти Antibot за 45 секунд. Возможно, куки устарели или IP заблокирован.")
                    log.error("!!! Обновите куки через главное меню и перезапустите парсер.")
                    break
                else:
                    log.warning("Не найдено ни одного отзыва на странице за 20 секунд.")
                    if "Отзывов пока нет" in driver.page_source:
                        log.info("На странице 'Отзывов пока нет'. Завершаю работу.")
                        break

            n_new, seen_hashes, last_index = parse_reviews_from_html(driver.page_source, seen_hashes, last_index, csv_file)
            log.info(f"  >> Новых сохранено: {n_new}. Всего в файле: {last_index}")
            
            save_checkpoint(checkpoint_file, last_index, seen_hashes, current_url)

            if n_new == 0 and page_num > 1:
                zero_new_reviews_streak += 1
            else:
                zero_new_reviews_streak = 0
            
            if zero_new_reviews_streak >= 5:
                log.info("Пять страниц подряд нет новых отзывов. Завершаю работу.")
                break

            try:
                next_button = driver.find_element(By.XPATH, "//a[.//div[text()='Дальше']]")
                current_url = next_button.get_attribute('href')
                page_num += 1
            except NoSuchElementException:
                log.info("Кнопка 'Дальше' не найдена. Это последняя страница.")
                break
            
    except KeyboardInterrupt:
        log.info("\nРабота прервана пользователем.")
    except Exception as e:
        log.critical(f"\nПроизошла критическая ошибка: {e}", exc_info=True)
    finally:
        if driver: driver.quit()
        save_checkpoint(checkpoint_file, last_index, seen_hashes, locals().get('current_url', ''))
        log.info(f"\nРабота завершена. Всего уникальных отзывов в файле: {last_index}.")


def show_menu():
    while True:
        print("\n---- Меню ----")
        print("1. Начать парсинг отзывов")
        print("2. Обновить Cookies (нужно будет войти в аккаунт)")
        print("3. Выход")
        choice = input("Выберите опцию: ").strip()

        if choice == '1':
            start_parsing()
        elif choice == '2':
            update_cookies()
        elif choice == '3':
            log.info("Выход из программы.")
            break
        else:
            log.warning("Неверный выбор. Введите 1, 2 или 3.")


if __name__ == "__main__":
    show_menu()