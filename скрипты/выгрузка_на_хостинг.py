"""Выгрузка сайта (папка docs/) на хостинг Hoster.kz → https://jaiylym.kz

Запускается сама на GitHub после каждого Push в рабочую ветку (.github/workflows/hosting.yml).
Отправляет только новые и изменённые файлы, а удалённые из docs/ убирает и с хостинга.
Файлы, которые этот скрипт не загружал, он не трогает.

Пароль FTP хранится в настройках GitHub (секрет FTP_PASSWORD), в коде его нет.
"""
import ftplib, hashlib, io, json, os, ssl, sys, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

САЙТ = Path(__file__).resolve().parent.parent / 'docs'
АДРЕС = os.environ.get('SITE_URL', 'https://jaiylym.kz').rstrip('/')
СЕРВЕР = os.environ.get('FTP_HOST', 'pkz63.hoster.kz')
ЛОГИН = os.environ.get('FTP_USER', 'jaiylym_github')
СПИСОК = 'vygruzka.json'      # на хостинге: что загружено (имя файла → контрольная сумма)


class FTPS(ftplib.FTP_TLS):
    """FTP с шифрованием. Канал данных повторно использует сессию управляющего – этого требуют многие серверы."""
    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def сумма(данные):
    return hashlib.sha256(данные).hexdigest()


def скачать(имя):
    """Файл с сайта; None, если его там нет."""
    ссылка = f'{АДРЕС}/{urllib.parse.quote(имя)}?v={time.time_ns()}'
    for попытка in range(4):
        try:
            with urllib.request.urlopen(ссылка, timeout=60) as ответ:
                return ответ.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            ошибка = e
        except OSError as e:
            ошибка = e
        time.sleep(3 * (попытка + 1))
    raise RuntimeError(f'сайт не отдаёт {имя}: {ошибка}')


def подключиться(пароль):
    ftp = FTPS(context=ssl.create_default_context(), timeout=90, encoding='utf-8')
    ftp.connect(СЕРВЕР, 21)
    ftp.login(ЛОГИН, пароль)
    ftp.prot_p()
    return ftp


def с_повтором(действие, пароль, ftp):
    """Выполнить действие; при обрыве связи подключиться заново и повторить."""
    for попытка in range(4):
        try:
            if ftp is None:
                ftp = подключиться(пароль)
            действие(ftp)
            return ftp
        except ftplib.error_perm:
            raise
        except (OSError, EOFError, ftplib.Error) as e:
            print(f'  связь прервалась ({e}), пробую ещё раз')
            ftp = None
            time.sleep(5 * (попытка + 1))
    raise RuntimeError('не удалось связаться с хостингом')


def загрузить(ftp, имя, данные):
    # Сначала под временным именем, потом замена: посетитель не увидит недокачанный файл
    путь = ''
    for папка in имя.split('/')[:-1]:
        путь += папка + '/'
        try:
            ftp.mkd(путь.rstrip('/'))
        except ftplib.error_perm:
            pass                       # папка уже есть
    временный = имя + '.tmp'
    ftp.storbinary(f'STOR {временный}', io.BytesIO(данные))
    ftp.rename(временный, имя)


def удалить(ftp, имя):
    try:
        ftp.delete(имя)
    except ftplib.error_perm as e:
        print(f'  не удалён {имя}: {e}')


def main():
    пароль = os.environ.get('FTP_PASSWORD')
    if not пароль:
        sys.exit('Нет пароля: добавьте секрет FTP_PASSWORD в Settings → Secrets and variables → Actions')
    if not (САЙТ / 'index.html').is_file():
        sys.exit('Нет docs/index.html – выгрузка остановлена')

    файлы = {п.relative_to(САЙТ).as_posix(): п.read_bytes() for п in sorted(САЙТ.rglob('*'))
             if п.is_file() and not п.name.startswith('.')}
    новое = {имя: сумма(д) for имя, д in файлы.items()}

    список = скачать(СПИСОК)
    if список is not None:
        старое = json.loads(список)
    else:                              # первый запуск: сверяемся с тем, что уже лежит на сайте
        print('Первый запуск: сравниваю сайт с папкой docs')
        with ThreadPoolExecutor(6) as пул:
            старое = {и: сумма(д) for и, д in zip(файлы, пул.map(скачать, файлы)) if д is not None}

    изменены = [и for и in новое if старое.get(и) != новое[и]]
    изменены.sort(key=lambda и: и == 'index.html')      # главную страницу – последней
    лишние = [и for и in старое if и not in новое]
    print(f'Файлов: {len(новое)}, загрузить: {len(изменены)}, удалить: {len(лишние)}')

    if изменены or лишние or список is None:
        ftp = None
        for имя in изменены:
            print('↑', имя)
            ftp = с_повтором(lambda f: загрузить(f, имя, файлы[имя]), пароль, ftp)
        for имя in лишние:
            print('×', имя)
            ftp = с_повтором(lambda f: удалить(f, имя), пароль, ftp)
        итог = json.dumps(новое, ensure_ascii=False, indent=0).encode()
        ftp = с_повтором(lambda f: загрузить(f, СПИСОК, итог), пароль, ftp)
        ftp.close()

    for имя in dict.fromkeys(изменены + ['index.html']):
        if сумма(скачать(имя) or b'') != новое[имя]:
            sys.exit(f'Проверка не прошла: на сайте другой файл {имя}')
    print(f'Готово: {АДРЕС} обновлён и проверен')


if __name__ == '__main__':
    main()
