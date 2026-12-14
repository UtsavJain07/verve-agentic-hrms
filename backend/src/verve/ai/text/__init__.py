"""Text helpers for the AI layer: counting embedding-model tokens and splitting sentences.

The token counter uses the vocabulary of BAAI's bge-small-en-v1.5 embedding model (MIT licence),
from the model's revision 5c38ec7c405ec4b44b94cc5a9bb96e735b38267a. `bge_vocab.hashes` keeps it
as one line per entry, in vocabulary order: the entry's UTF-8 bytes hashed with
`hashlib.blake2b(digest_size=8, person=b"bge-vocab-v1")`, in hex. The file holds no word.
"""
