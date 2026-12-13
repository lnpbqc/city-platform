# Adapted for offline building inference. See vendor/UPSTREAM.md.
import numpy as np
import torch



class Tokenizer:
    def __init__(self, num_classes: int, num_bins: int, width: int, height: int, max_len=256):
        self.num_classes = num_classes
        self.num_bins = num_bins
        self.width = width
        self.height = height
        self.max_len = max_len

        self.BOS_code = num_bins
        self.EOS_code = self.BOS_code + 1
        self.PAD_code = self.EOS_code + 1

        self.vocab_size = num_bins + 3 #+ num_classes

    def dequantize(self, x: np.array):
        """
        x is an integer between [0, num_bins-1]
        """

        return x.astype('float32') / (self.num_bins - 1)

    def decode(self, tokens: torch.Tensor):
        """
        tokens: torch.LongTensor with shape [L]
        """

        mask = tokens != self.PAD_code
        tokens = tokens[mask]
        tokens = tokens[1:-1]
        assert len(tokens) % 2 == 0, "Invalid tokens!"

        coords = []
        for i in range(2, len(tokens)+1, 2):
            coord = tokens[i-2: i]
            coords.append([int(item) for item in coord])
        coords = np.array(coords)
        coords = self.dequantize(coords)

        if len(coords) > 0:
            coords[:, 0] = coords[:, 0] * self.width
            coords[:, 1] = coords[:, 1] * self.height

        return coords
