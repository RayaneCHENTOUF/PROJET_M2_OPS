FROM apache/airflow:2.9.2

# PyTorch CPU d'abord : sinon pip installe la version CUDA (~3-4 Go inutiles sur CPU)
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

# Seulement les dependances necessaires au collecteur et au clustering.
# SQLAlchemy est deja fourni par Airflow : ne pas ecraser sa version.
RUN pip install --no-cache-dir feedparser==6.0.11 PyMySQL==1.1.1 \
    sentence-transformers==5.2.3 scikit-learn==1.7.2 \
    numpy==1.26.4   # pandas de l'image Airflow est compile pour numpy 1.x
