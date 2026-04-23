from collections import defaultdict

import numpy as np
import re

try:
    from blingfire import text_to_sentences_and_offsets
except Exception:
    text_to_sentences_and_offsets = None


MAX_CONTEXT_SENTENCE_LENGTH = 1000


def _fallback_sentence_offsets(text):
    text = text or ""
    if not text.strip():
        return "", []

    offsets = []
    start = 0
    for match in re.finditer(r".+?(?:[.!?](?:\s+|$)|\n+|$)", text, re.DOTALL):
        chunk = match.group(0)
        chunk_start = match.start()
        chunk_end = match.end()
        if chunk.strip():
            offsets.append((chunk_start, chunk_end))
            start = chunk_end

    if not offsets and text.strip():
        offsets.append((0, len(text)))

    return text, offsets


def _sentence_offsets(text):
    if text_to_sentences_and_offsets is not None:
        return text_to_sentences_and_offsets(text)
    return _fallback_sentence_offsets(text)

class ChunkExtractor:
    def _extract_chunks(self, interaction_id, text):
        """
        Extracts and returns chunks from given HTML source.

        Note: This function is for demonstration purposes only.
        We are treating an independent sentence as a chunk here,
        but you could choose to chunk your text more cleverly than this.

        Parameters:
            interaction_id (str): [Nonsense]  Interaction ID that this HTML source belongs to.
            text (str): content from which to extract chunks.

        Returns:
            Tuple[str, List[str]]: A tuple containing the interaction ID and a list of sentences extracted from the HTML content.
        """



        # Extract offsets of sentences from the text
        _, offsets = _sentence_offsets(text)

        # Initialize a list to store sentences
        chunks = []
        starts = []
        ends = []

        # Iterate through the list of offsets and extract sentences
        for start, end in offsets:
            # Extract the sentence and limit its length
            sentence = text[start:end][:MAX_CONTEXT_SENTENCE_LENGTH]
            chunks.append(sentence)
            starts.append(start)
            ends.append(end)


        return interaction_id, chunks, starts, ends
    
    
    def chunk_single_doc(self, text):
        """
        Extracts and returns chunks from one doc.
        :param text (str):  The doc to be chunked
        :return: List[str]: A list of sentences extracted from the doc.
        """
        _, offsets = _sentence_offsets(text)

        # Initialize a list to store sentences
        chunks = []
        starts = []
        ends = []

        # Iterate through the list of offsets and extract sentences
        for start, end in offsets:
            # Extract the sentence and limit its length
            sentence = text[start:end][:MAX_CONTEXT_SENTENCE_LENGTH]
            chunks.append(sentence)
            starts.append(start)
            ends.append(end)

        return chunks, starts, ends

    
    def extract_chunks(self, batch_interaction_ids, batch_search_results):
        """
        Extracts chunks from given batch search results.

        Parameters:
            batch_interaction_ids (List[str]): List of interaction IDs.
            batch_search_results (List[List[Dict]]): List of search results batches, each containing HTML text.

        Returns:
            Tuple[np.ndarray, np.ndarray]: A tuple containing an array of chunks and an array of corresponding interaction IDs.
        """
        chunk_results = [
            self._extract_chunks(
                interaction_id=batch_interaction_ids[idx],
                text=text
            )
            for idx, search_results in enumerate(batch_search_results)
            for text in search_results
        ]

        chunk_dictionary = defaultdict(list)

        for interaction_id, _chunks, _, _ in chunk_results:
            chunk_dictionary[interaction_id].extend(_chunks)

        # Flatten chunks and keep a map of corresponding interaction_ids
        chunks, chunk_interaction_ids = self._flatten_chunks(chunk_dictionary)

        return chunks, chunk_interaction_ids

    def _flatten_chunks(self, chunk_dictionary):
        """
        Flattens the chunk dictionary into separate lists for chunks and their corresponding interaction IDs.

        Parameters:
            chunk_dictionary (defaultdict): Dictionary with interaction IDs as keys and lists of chunks as values.

        Returns:
            Tuple[np.ndarray, np.ndarray]: A tuple containing an array of chunks and an array of corresponding interaction IDs.
        """
        chunks = []
        chunk_interaction_ids = []

        for interaction_id, _chunks in chunk_dictionary.items():
            # De-duplicate chunks within the scope of an interaction ID
            unique_chunks = list(set(_chunks))
            chunks.extend(unique_chunks)
            chunk_interaction_ids.extend([interaction_id] * len(unique_chunks))

        # Convert to numpy arrays for convenient slicing/masking operations later
        chunks = np.array(chunks)
        chunk_interaction_ids = np.array(chunk_interaction_ids)

        return chunks, chunk_interaction_ids
