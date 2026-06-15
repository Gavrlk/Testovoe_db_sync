-- Образец (тестовая БД)

CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(100) NOT NULL,
    email VARCHAR(200) NOT NULL UNIQUE,
    age INTEGER
);

CREATE TABLE posts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    title VARCHAR(255) NOT NULL,
    body TEXT
);

CREATE INDEX idx_posts_user_id ON posts (user_id);

-- Новая таблица, которой нет в боевой БД
CREATE TABLE categories (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE
);

INSERT INTO users (username, email, age) VALUES
    ('alice', 'alice@example.com', 25),
    ('bob', 'bob@example.com', 30),
    ('charlie', 'charlie@example.com', 22);

INSERT INTO posts (user_id, title, body) VALUES
    (1, 'Первый пост', 'Текст первого поста'),
    (2, 'Второй пост', 'Текст второго поста');

INSERT INTO categories (name) VALUES
    ('Технологии'),
    ('Наука');
