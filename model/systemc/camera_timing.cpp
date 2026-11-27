#include <systemc>

#include <iomanip>
#include <iostream>

SC_MODULE(CameraTiming) {
    unsigned frames = 0;

    SC_CTOR(CameraTiming) {
        SC_THREAD(capture);
    }

    void capture() {
        const sc_core::sc_time interval(33333, sc_core::SC_US);
        while (frames < 5) {
            wait(interval);
            ++frames;
            std::cout << "frame=" << frames << " sim_ms=" << std::fixed
                      << std::setprecision(3)
                      << sc_core::sc_time_stamp().to_seconds() * 1000.0 << '\n';
        }
    }
};

int sc_main(int, char**) {
    CameraTiming camera("camera");
    sc_core::sc_start();
    const sc_core::sc_time expected(166665, sc_core::SC_US);
    return camera.frames == 5 && sc_core::sc_time_stamp() == expected ? 0 : 1;
}
