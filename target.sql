-- Боевая БД (устаревшая версия)

CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(100) NOT NULL,
    email VARCHAR(200) NOT NULL
    -- колонки age нет — должна добавиться
);

CREATE TABLE posts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER,
    title VARCHAR(255) NOT NULL,
    body TEXT
);

-- Таблица, которой нет в образце — скрипт спросит что делать
CREATE TABLE old_logs (
    id SERIAL PRIMARY KEY,
    message TEXT
);

INSERT INTO users (username, email) VALUES
    ('alice', 'alice@example.com'),    -- совпадает с образцом, не тронется
    ('dave', 'dave@example.com');      -- только в боевой, не тронется

INSERT INTO posts (user_id, title, body) VALUES
    (1, 'Старый пост', 'Этот пост только в боевой');

INSERT INTO old_logs (message) VALUES
    ('лог 1'),
    ('лог 2');
