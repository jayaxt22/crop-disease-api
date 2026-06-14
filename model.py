import numpy as np
from PIL import Image
from io import BytesIO
import tensorflow as tf

model  = None
labels = []

def _load():
    global model, labels

    if model is not None:
        return

    with open("labels.txt") as f:
        labels = [line.strip() for line in f]

    num_classes = len(labels)

    # Rebuild the exact same architecture from train.py
    m = tf.keras.models.Sequential([
        tf.keras.layers.Conv2D(32, (3,3), activation='relu', input_shape=(224,224,3)),
        tf.keras.layers.MaxPooling2D(),
        tf.keras.layers.Conv2D(64, (3,3), activation='relu'),
        tf.keras.layers.MaxPooling2D(),
        tf.keras.layers.Conv2D(128, (3,3), activation='relu'),
        tf.keras.layers.MaxPooling2D(),
        tf.keras.layers.Flatten(),
        tf.keras.layers.Dense(128, activation='relu'),
        tf.keras.layers.Dense(num_classes, activation='softmax')
    ])

    # Load only the weights — skips the broken InputLayer config
    m.load_weights("keras_model.h5")
    m.compile(optimizer='adam', loss='sparse_categorical_crossentropy')

    model = m
    print(f"[model] loaded — {num_classes} classes")


def predict_image(image_bytes):
    _load()
    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    img = img.resize((224, 224))
    arr = np.array(img, dtype=np.float32) / 255.0
    arr = np.expand_dims(arr, axis=0)
    preds = model.predict(arr, verbose=0)
    idx   = int(np.argmax(preds))
    return {
        "class":      labels[idx],
        "confidence": float(preds[0][idx]) * 100
    }