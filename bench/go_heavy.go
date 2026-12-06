package main

import (
	"fmt"
	"sync"
	"sync/atomic"
	"time"
)

const N = 1000000

// same hash-mix kernel as bench/par_heavy_seq.poet
func heavy(x int64) int64 {
	acc := x
	for k := int64(0); k < 1000; k++ {
		acc = acc*6364136223846793005 + x + k
	}
	return acc
}

func main() {
	nums := make([]int64, N)
	for i := range nums {
		nums[i] = int64(i)
	}

	// sequential
	t0 := time.Now()
	total := int64(0)
	for _, v := range nums {
		total += heavy(v)
	}
	dSeq := time.Since(t0)

	// parallel: 8 goroutine slices, atomic add into partials
	const G = 8
	partials := make([]int64, G)
	var wg sync.WaitGroup
	t1 := time.Now()
	for g := 0; g < G; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			var acc int64
			for i := g * N / G; i < (g+1)*N/G; i++ {
				acc += heavy(nums[i])
			}
			atomic.StoreInt64(&partials[g], acc)
		}(g)
	}
	wg.Wait()
	for _, p := range partials {
		total2 := p
		_ = total2
	}
	var parTotal int64
	for _, p := range partials {
		parTotal += p
	}
	dPar := time.Since(t1)

	fmt.Printf("seq  %d %v\n", total, dSeq)
	fmt.Printf("par  %d %v\n", parTotal, dPar)
	fmt.Printf("speedup %.2fx\n", float64(dSeq)/float64(dPar))

	// THE COMPARISON POINT: Go compiles this silently-racy analogue with no
	// error. The lost update is only visible under `go run -race`.
	racy := int64(0)
	for g := 0; g < G; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < 125; i++ {
				racy = racy + 1 // data race, silently accepted by go build
			}
		}()
	}
	wg.Wait()
	fmt.Printf("racy counter (want 1000): %d  <- silent lost updates\n", racy)
}
