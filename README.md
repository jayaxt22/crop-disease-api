# 🌿 Crop Disease Prediction API  –  v3

Full-stack Flask server with **MySQL persistence**, **user auth**, **dataset import**, and **multilanguage** support for 12 Indian languages.

---

## Project Structure

```
crop_api/
├── app.py          ← main Flask application
├── auth.py         ← registration, login, token auth
├── database.py     ← MySQL connection helpers
├── dataset.py      ← folder scanner + DB importer
├── schema.sql      ← MySQL table definitions
├── requirements.txt
├── .env.example
└── uploads/        ← prediction images saved here (auto-created)
```

---

## Setup

### 1. MySQL
```sql
CREATE USER 'crop_user'@'localhost' IDENTIFIED BY 'strongpassword';
GRANT ALL PRIVILEGES ON crop_disease_db.* TO 'crop_user'@'localhost';
FLUSH PRIVILEGES;
```
Tables are created automatically on first startup via `init_db()`.

### 2. Python
```bash
pip install -r requirements.txt
cp .env.example .env        # fill in your values
export $(cat .env | xargs)
python app.py
```

---

## API Reference

### Auth

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/auth/register` | Create account |
| POST | `/auth/login` | Get bearer token |
| GET  | `/auth/me` | Current user info |

**Register**
```bash
curl -X POST http://localhost:5000/auth/register \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Ramesh Kumar",
    "phone": "9876543210",
    "username": "ramesh_farmer",
    "password": "SecurePass123",
    "village": "Khargone",
    "district": "Khargone",
    "state": "Madhya Pradesh",
    "farm_size_acres": 5.5,
    "primary_crop": "Wheat",
    "preferred_lang": "hi"
  }'
```

**Login**
```bash
curl -X POST http://localhost:5000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "ramesh_farmer", "password": "SecurePass123"}'
# → returns { "token": "abc123...", "user": {...} }
```

---

### Predict

Both endpoints work with or without a Bearer token.  
When logged in, the user's `preferred_lang` is used as default language.

**Multipart upload**
```bash
curl -X POST "http://localhost:5000/predict?lang=hi" \
  -H "Authorization: Bearer <token>" \
  -F "image=@wheat_leaf.jpg"
```

**Base64 JSON**
```bash
curl -X POST http://localhost:5000/predict/base64 \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"image": "<base64>", "filename": "leaf.jpg", "lang": "pa"}'
```

---

### Prediction History (requires login)

```bash
# List
curl http://localhost:5000/predictions?page=1&limit=20 \
  -H "Authorization: Bearer <token>"

# Detail with full JSON
curl http://localhost:5000/predictions/42 \
  -H "Authorization: Bearer <token>"
```

---

### Dataset

**Import a folder**
```bash
curl -X POST http://localhost:5000/dataset/import \
  -H "Content-Type: application/json" \
  -d '{"path": "/home/user/PlantVillage"}'
```

Expected folder layout (PlantVillage-style):
```
PlantVillage/
  train/
    Wheat___Yellow_Rust/
      img001.jpg
    Wheat___Healthy/
      img002.jpg
  val/
    ...
```

**Stats**
```bash
curl http://localhost:5000/dataset/stats
```

**Browse images**
```bash
curl "http://localhost:5000/dataset/images?crop=Wheat&split=train&page=1"
```

---

### Utilities

```bash
curl http://localhost:5000/health
curl http://localhost:5000/languages
```

---

## Supported Languages

| Code | Language | Script |
|------|----------|--------|
| `en` | English | Latin |
| `hi` | Hindi | हिन्दी |
| `mr` | Marathi | मराठी |
| `pa` | Punjabi | ਪੰਜਾਬੀ |
| `ta` | Tamil | தமிழ் |
| `te` | Telugu | తెలుగు |
| `kn` | Kannada | ಕನ್ನಡ |
| `bn` | Bengali | বাংলা |
| `gu` | Gujarati | ગુજરાતી |
| `or` | Odia | ଓଡ଼ିଆ |
| `ur` | Urdu | اردو |
| `ml` | Malayalam | മലയാളം |

---

## Database Tables

| Table | Purpose |
|-------|---------|
| `users` | Farmer accounts with location + farm profile |
| `sessions` | Bearer tokens with expiry |
| `predictions` | Every prediction with full JSON blob |
| `prediction_diseases` | Normalised per-disease rows |
| `dataset_images` | Imported image metadata from folder dataset |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | required | Anthropic API key |
| `DB_HOST` | localhost | MySQL host |
| `DB_PORT` | 3306 | MySQL port |
| `DB_USER` | root | MySQL user |
| `DB_PASS` | (empty) | MySQL password |
| `DB_NAME` | crop_disease_db | Database name |
| `PORT` | 5000 | Flask port |
| `UPLOAD_FOLDER` | uploads | Where prediction images are stored |
| `TOKEN_TTL_HOURS` | 72 | Session token lifetime |
