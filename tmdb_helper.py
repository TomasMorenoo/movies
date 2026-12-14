import os
import requests
from dotenv import load_dotenv

load_dotenv()
TMDB_API_KEY = os.getenv('TMDB_API_KEY')
BASE_URL = 'https://api.themoviedb.org/3'

def search_movie(query):
    url = f"{BASE_URL}/search/movie"
    params = {
        'api_key': TMDB_API_KEY,
        'query': query,
        'language': 'es-ES'
    }
    response = requests.get(url, params=params, timeout=10)
    if response.status_code == 200:
        return response.json().get('results', [])
    return []

def get_movie_details(tmdb_id):
    url = f"{BASE_URL}/movie/{tmdb_id}"
    params = {
        'api_key': TMDB_API_KEY,
        'language': 'es-ES',
        'append_to_response': 'credits'
    }
    response = requests.get(url, params=params, timeout=10)
    if response.status_code == 200:
        return response.json()
    return None

def get_movie_keywords(tmdb_id):
    url = f"{BASE_URL}/movie/{tmdb_id}/keywords"
    params = {'api_key': TMDB_API_KEY}
    try:
        response = requests.get(url, params=params, timeout=10)
        if response.status_code == 200:
            return [k['name'] for k in response.json().get('keywords', [])]
    except:
        pass
    return []
